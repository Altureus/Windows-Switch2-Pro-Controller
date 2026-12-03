#!/usr/bin/env python3
r"""
usbip.py -- serve one virtual USB device over USB/IP (the device's side).

USB/IP carries USB traffic over a TCP connection. A client driver (usbip-win2 on
Windows, `usbip attach` on Linux) connects to this server, and the operating
system then sees a USB device plugged in whose every transfer is answered here,
in Python. Pure standard library.

    class MyDevice(usbip.Device):
        device_descriptor = bytes.fromhex("1201...")
        config_descriptor = bytes.fromhex("0902...")
        strings = {1: "Maker", 2: "Product"}

        def out(self, endpoint, data): ...         # the host wrote to the device
        def control(self, setup, data): ...        # class and vendor requests

    server = usbip.Server(MyDevice())              # 127.0.0.1 only
    server.start()
    ...
    server.device.link.send_in(1, report)          # the device has data for the host

Protocol: https://docs.kernel.org/usb/usbip_protocol.html (version 1.1.1). All
fields are big-endian; a USB setup packet inside is little-endian as always.
Isochronous transfers are not supported.
"""
import collections
import socket
import struct
import threading

VERSION = 0x0111
PORT = 3240                              # the registered USB/IP port

OP_REQ_DEVLIST, OP_REP_DEVLIST = 0x8005, 0x0005
OP_REQ_IMPORT, OP_REP_IMPORT = 0x8003, 0x0003
CMD_SUBMIT, CMD_UNLINK, RET_SUBMIT, RET_UNLINK = 1, 2, 3, 4
DIR_OUT, DIR_IN = 0, 1
SPEED_LOW, SPEED_FULL, SPEED_HIGH = 1, 2, 3

# Linux error numbers: the protocol reports a transfer's result with them
EPIPE = 32                               # the endpoint stalled (request not supported)
ECONNRESET = 104                         # the transfer was cancelled

_OP = struct.Struct(">HHI")              # version, code, status
_DEVICE = struct.Struct(">256s32sIIIHHHBBBBBB")
_HEADER = struct.Struct(">5I")           # command, seqnum, devid, direction, endpoint
_SUBMIT = struct.Struct(">IiiiI8s")      # flags, length, start frame, packets, interval, setup
_RET_SUBMIT = struct.Struct(">5IiiiiI8x")
_RET_UNLINK = struct.Struct(">5Ii24x")
MAX_TRANSFER = 1 << 20                   # refuse absurd lengths from a broken client

# standard requests (USB 2.0 chapter 9)
GET_STATUS, SET_ADDRESS, GET_DESCRIPTOR = 0x00, 0x05, 0x06
GET_CONFIGURATION, SET_CONFIGURATION = 0x08, 0x09
GET_INTERFACE, SET_INTERFACE = 0x0A, 0x0B
DESC_DEVICE, DESC_CONFIG, DESC_STRING = 1, 2, 3


def string_descriptor(text):
    data = text.encode("utf-16-le")
    return bytes([len(data) + 2, DESC_STRING]) + data


def interfaces_of(config_descriptor):
    """(class, subclass, protocol) of each interface's first setting, in order."""
    found, at = {}, 0
    while at + 2 <= len(config_descriptor):
        length, kind = config_descriptor[at], config_descriptor[at + 1]
        if length < 2:
            break
        if kind == 4 and at + 9 <= len(config_descriptor):
            number = config_descriptor[at + 2]
            found.setdefault(number, tuple(config_descriptor[at + 5:at + 8]))
        at += length
    return [found[n] for n in sorted(found)]


class Device:
    """What a virtual device gives the server. Subclass it and fill these in."""

    busid = "1-1"
    busnum, devnum = 1, 1
    speed = SPEED_FULL
    device_descriptor = b""              # 18 bytes
    config_descriptor = b""              # the configuration with its interfaces and endpoints
    strings = {}                         # string index -> text
    languages = (0x0409,)

    link = None                          # the Link to the host while one is attached

    def attached(self, link):
        """A host took the device. link.send_in() reaches it from now on."""
        self.link = link

    def detached(self):
        """The host went away (unplugged, closed, lost)."""
        self.link = None

    def control(self, setup, data):
        """A class or vendor request on endpoint 0. setup is the 8-byte setup packet,
        data what the host sent with it. Return the bytes to send back (b"" to just
        accept), or None to stall, which is how a device says "not supported"."""
        return None

    def out(self, endpoint, data):
        """The host wrote data to an OUT endpoint (1..15)."""

    def string(self, index):
        """Text of a string descriptor as descriptor bytes, or None to stall."""
        if index == 0:
            return bytes([2 + 2 * len(self.languages), DESC_STRING]) + b"".join(
                struct.pack("<H", language) for language in self.languages)
        text = self.strings.get(index)
        return None if text is None else string_descriptor(text)

    # ---- the requests every USB device answers the same way -----------------
    def standard(self, setup, data):
        request_type, request, value, index, length = struct.unpack("<BBHHH", setup)
        if request_type & 0x60:                              # class or vendor
            return self.control(setup, data)
        if request == GET_DESCRIPTOR and request_type == 0x80:
            kind, which = value >> 8, value & 0xFF
            if kind == DESC_DEVICE:
                return self.device_descriptor
            if kind == DESC_CONFIG and which == 0:
                return self.config_descriptor
            if kind == DESC_STRING:
                return self.string(which)
            return self.control(setup, data)                 # qualifier, BOS...: device's call
        if request == GET_DESCRIPTOR:                        # to an interface: HID and such
            return self.control(setup, data)
        if request == GET_STATUS:
            return b"\x00\x00"
        if request == GET_CONFIGURATION:
            return b"\x01"
        if request == GET_INTERFACE:
            return b"\x00"
        if request in (SET_ADDRESS, SET_CONFIGURATION, SET_INTERFACE):
            return b""
        if request in (0x01, 0x03):                          # clear / set feature
            return b""
        return self.control(setup, data)


class Link:
    """One host attached to the device: the open connection and the transfers the
    host is waiting on. Safe to use from any thread."""

    def __init__(self, sock, device):
        self._sock = sock
        self._device = device
        self._lock = threading.Lock()
        self._waiting = collections.defaultdict(collections.deque)   # endpoint -> requests
        self._ready = collections.defaultdict(collections.deque)     # endpoint -> data
        self.closed = False

    # ---- device -> host -----------------------------------------------------
    def send_in(self, endpoint, data, keep=True):
        """Hand data to the host on an IN endpoint (1..15). If the host is not asking
        for any right now: keep=True queues it for the next request (replies), and
        keep=False drops it (a state report that would be stale by then).
        Returns True if it was sent or queued."""
        with self._lock:
            if self.closed:
                return False
            waiting = self._waiting[endpoint]
            if not waiting:
                if keep:
                    self._ready[endpoint].append(bytes(data))
                return keep
            rest = self._complete_in(waiting.popleft(), data)
            while rest and waiting:                          # too long for one request
                rest = self._complete_in(waiting.popleft(), rest)
            if rest and keep:
                self._ready[endpoint].appendleft(rest)
            return True

    def waiting_on(self, endpoint):
        """How many IN requests the host has outstanding on this endpoint."""
        with self._lock:
            return len(self._waiting[endpoint])

    def _complete_in(self, request, data):
        """Answer one IN request with as much of data as it has room for.
        Returns what did not fit. Call with the lock held."""
        seqnum, room, start_frame, packets = request
        part = bytes(data[:room])
        self._send(_RET_SUBMIT.pack(RET_SUBMIT, seqnum, 0, 0, 0, 0, len(part),
                                    start_frame, packets, 0) + part)
        return bytes(data[room:])

    def _send(self, data):
        try:
            self._sock.sendall(data)
        except OSError:
            self.closed = True

    # ---- host -> device -----------------------------------------------------
    def serve(self):
        """Answer the host's transfers until the connection ends."""
        try:
            while not self.closed:
                head = _recv(self._sock, _HEADER.size + 28)
                if head is None:
                    break
                command, seqnum, _devid, direction, endpoint = _HEADER.unpack_from(head)
                if command == CMD_SUBMIT:
                    if not self._submit(head, seqnum, direction, endpoint):
                        break
                elif command == CMD_UNLINK:
                    self._unlink(seqnum, struct.unpack_from(">I", head, _HEADER.size)[0])
                else:
                    break                                    # not USB/IP: hang up
        finally:
            with self._lock:
                self.closed = True
                self._waiting.clear()
                self._ready.clear()

    def _submit(self, head, seqnum, direction, endpoint):
        _flags, length, start_frame, packets, _interval, setup = _SUBMIT.unpack_from(
            head, _HEADER.size)
        if not 0 <= length <= MAX_TRANSFER:
            return False
        data = b""
        if direction == DIR_OUT and length:
            data = _recv(self._sock, length)
            if data is None:
                return False
        echo = (start_frame, packets)                        # as the Linux server does

        if endpoint == 0:
            try:
                reply = self._device.standard(setup, data)
            except Exception:
                reply = None                                 # a device bug reads as a stall
            wanted = struct.unpack_from("<H", setup, 6)[0]
            with self._lock:
                if reply is None:
                    self._ret(seqnum, -EPIPE, 0, echo)
                elif direction == DIR_IN:
                    self._ret(seqnum, 0, 0, echo, bytes(reply[:min(wanted, length)]))
                else:
                    self._ret(seqnum, 0, len(data), echo)
            return True

        if direction == DIR_OUT:
            try:
                self._device.out(endpoint, data)
            except Exception:
                pass
            with self._lock:
                self._ret(seqnum, 0, len(data), echo)
            return True

        request = (seqnum, length, start_frame, packets)
        with self._lock:
            ready = self._ready[endpoint]
            if ready:
                rest = self._complete_in(request, ready.popleft())
                if rest:
                    ready.appendleft(rest)
            else:
                self._waiting[endpoint].append(request)      # answered by send_in()
        return True

    def _ret(self, seqnum, status, actual, echo, data=b""):
        if data:
            actual = len(data)
        self._send(_RET_SUBMIT.pack(RET_SUBMIT, seqnum, 0, 0, 0, status, actual,
                                    echo[0], echo[1], 0) + data)

    def _unlink(self, seqnum, victim):
        """The host gave up on a transfer. If it was still waiting it is forgotten
        and never answered; either way the unlink itself is."""
        with self._lock:
            status = 0
            for waiting in self._waiting.values():
                for request in waiting:
                    if request[0] == victim:
                        waiting.remove(request)
                        status = -ECONNRESET
                        break
                if status:
                    break
            self._send(_RET_UNLINK.pack(RET_UNLINK, seqnum, 0, 0, 0, status))

    def close(self):
        self.closed = True
        for step in (lambda: self._sock.shutdown(socket.SHUT_RDWR), self._sock.close):
            try:
                step()
            except OSError:
                pass


def _recv(sock, count):
    """Exactly count bytes, or None if the connection ended first."""
    parts = []
    while count:
        try:
            part = sock.recv(count)
        except OSError:
            return None
        if not part:
            return None
        parts.append(part)
        count -= len(part)
    return b"".join(parts)


class Server:
    """Offers one Device to USB/IP clients on this computer."""

    def __init__(self, device, host="127.0.0.1", port=PORT):
        self.device = device
        self._address = (host, port)
        self._listener = None
        self._thread = None
        self._lock = threading.Lock()
        self._link = None
        self._closing = False

    @property
    def port(self):
        return self._listener.getsockname()[1] if self._listener else self._address[1]

    @property
    def attached(self):
        link = self._link
        return bool(link and not link.closed)

    def start(self):
        """Start listening. Raises OSError if the port is taken."""
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            listener.bind(self._address)
            listener.listen(4)
            listener.settimeout(0.2)             # so close() is noticed on every system
        except OSError:
            listener.close()
            raise
        self._listener = listener
        self._thread = threading.Thread(target=self._accept, name="usbip-server", daemon=True)
        self._thread.start()
        return self

    def close(self):
        """Stop serving. The port is free again when this returns."""
        self._closing = True
        link = self._link
        if link:
            link.close()
        thread = self._thread
        if thread and thread is not threading.current_thread():
            thread.join(2.0)                     # a socket in accept() keeps its port
        if self._listener:
            try:
                self._listener.close()
            except OSError:
                pass

    # ---- connections --------------------------------------------------------
    def _accept(self):
        while not self._closing:
            try:
                sock, _peer = self._listener.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            sock.settimeout(None)
            threading.Thread(target=self._client, args=(sock,), name="usbip-client",
                             daemon=True).start()

    def _client(self, sock):
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)   # reports are tiny
            head = _recv(sock, _OP.size)
            if head is None:
                return
            version, code, _status = _OP.unpack(head)
            if version != VERSION:
                return
            if code == OP_REQ_DEVLIST:
                self._list(sock)
            elif code == OP_REQ_IMPORT:
                self._import(sock)
        finally:
            try:
                sock.close()
            except OSError:
                pass

    def _record(self):
        d, descriptor = self.device, self.device.device_descriptor
        vendor, product, release = struct.unpack_from("<HHH", descriptor, 8)
        path = f"/sys/devices/virtual/usbip/{d.busid}".encode()
        return _DEVICE.pack(path, d.busid.encode(), d.busnum, d.devnum, d.speed,
                            vendor, product, release, descriptor[4], descriptor[5],
                            descriptor[6], 1, descriptor[17],
                            len(interfaces_of(d.config_descriptor)))

    def _list(self, sock):
        if self.attached:                                    # in use: nothing to offer
            sock.sendall(_OP.pack(VERSION, OP_REP_DEVLIST, 0) + struct.pack(">I", 0))
            return
        interfaces = b"".join(bytes(i) + b"\x00"
                              for i in interfaces_of(self.device.config_descriptor))
        sock.sendall(_OP.pack(VERSION, OP_REP_DEVLIST, 0) + struct.pack(">I", 1)
                     + self._record() + interfaces)

    def _import(self, sock):
        busid = _recv(sock, 32)
        if busid is None:
            return
        wanted = busid.split(b"\x00", 1)[0].decode("ascii", "replace")
        with self._lock:
            free = not self.attached and not self._closing
            if wanted != self.device.busid or not free:
                sock.sendall(_OP.pack(VERSION, OP_REP_IMPORT, 1))
                return
            link = self._link = Link(sock, self.device)
        sock.sendall(_OP.pack(VERSION, OP_REP_IMPORT, 0) + self._record())
        try:
            self.device.attached(link)
            link.serve()
        finally:
            link.closed = True
            try:
                self.device.detached()
            except Exception:
                pass
            with self._lock:
                if self._link is link:
                    self._link = None
