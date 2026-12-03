"""A small USB/IP client for the tests: what a host's driver sends to usbip.Server."""
import socket
import struct

import usbip

HEADER = struct.Struct(">5I")
SUBMIT = struct.Struct(">IiiiI8s")
RET = struct.Struct(">5IiiiiI8x")


def setup_packet(request_type, request, value=0, index=0, length=0):
    return struct.pack("<BBHHH", request_type, request, value, index, length)


class Client:
    def __init__(self, port):
        self.port = port
        self.sock = None
        self.seqnum = 0
        self._reads = set()              # sequence numbers of IN requests not yet answered
        self._aside = {}                 # replies read while waiting for another one

    # ---- the two short conversations ---------------------------------------
    def _open(self):
        sock = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        return sock

    def devlist(self):
        """The raw OP_REP_DEVLIST reply."""
        with self._open() as sock:
            sock.sendall(struct.pack(">HHI", usbip.VERSION, usbip.OP_REQ_DEVLIST, 0))
            sock.shutdown(socket.SHUT_WR)
            return _all(sock)

    def attach(self, busid="1-1"):
        """Import the device. Returns the reply's status and its device record."""
        self.sock = self._open()
        self.sock.sendall(struct.pack(">HHI32s", usbip.VERSION, usbip.OP_REQ_IMPORT, 0,
                                      busid.encode()))
        _version, _code, status = struct.unpack(">HHI", self.read(8))
        return status, (self.read(312) if status == 0 else b"")

    def close(self):
        if self.sock:
            self.sock.close()
            self.sock = None

    # ---- transfers ----------------------------------------------------------
    def read(self, count):
        data = b""
        while len(data) < count:
            part = self.sock.recv(count - len(data))
            if not part:
                raise EOFError("the server closed the connection")
            data += part
        return data

    def submit(self, endpoint, direction, length=0, data=b"", setup=bytes(8),
               start_frame=0, packets=-1):
        """Send one transfer request; returns its sequence number."""
        self.seqnum += 1
        if direction == usbip.DIR_OUT:
            length = len(data)
        else:
            self._reads.add(self.seqnum)
        self.sock.sendall(
            HEADER.pack(usbip.CMD_SUBMIT, self.seqnum, 0x00010001, direction, endpoint)
            + SUBMIT.pack(0, length, start_frame, packets, 4, setup)
            + (data if direction == usbip.DIR_OUT else b""))
        return self.seqnum

    def unlink(self, victim):
        self.seqnum += 1
        self.sock.sendall(HEADER.pack(usbip.CMD_UNLINK, self.seqnum, 0x00010001, 0, 0)
                          + struct.pack(">I24x", victim))
        return self.seqnum

    def reply(self, timeout=5.0):
        """The next reply: a dict with command, seqnum, status, actual, data,
        start_frame and packets. Raises socket.timeout if none comes."""
        self.sock.settimeout(timeout)
        head = self.read(48)
        command, seqnum, _devid, _direction, _endpoint = HEADER.unpack_from(head)
        if command == usbip.RET_UNLINK:
            return {"command": command, "seqnum": seqnum,
                    "status": struct.unpack_from(">i", head, 20)[0]}
        (_c, _s, _d, _dir, _ep, status, actual, start_frame, packets,
         _errors) = RET.unpack(head)
        is_read = seqnum in self._reads
        self._reads.discard(seqnum)
        data = self.read(actual) if is_read and actual > 0 else b""
        return {"command": command, "seqnum": seqnum, "status": status, "actual": actual,
                "data": data, "start_frame": start_frame, "packets": packets}

    def transfer_in(self, endpoint, length, **kw):
        return self.submit(endpoint, usbip.DIR_IN, length, **kw)

    def transfer_out(self, endpoint, data, **kw):
        return self.submit(endpoint, usbip.DIR_OUT, data=data, **kw)

    # ---- whole exchanges -----------------------------------------------------
    def control_in(self, request_type, request, value=0, index=0, length=255):
        """A control read. Returns the data, or None if the device stalled."""
        seqnum = self.transfer_in(0, length, setup=setup_packet(
            request_type, request, value, index, length))
        reply = self.wait_for(seqnum)
        return None if reply["status"] else reply["data"]

    def control_out(self, request_type, request, value=0, index=0, data=b""):
        seqnum = self.transfer_out(0, data, setup=setup_packet(
            request_type, request, value, index, len(data)))
        return self.wait_for(seqnum)["status"]

    def write(self, endpoint, data):
        return self.wait_for(self.transfer_out(endpoint, data))

    def read_in(self, endpoint, length=64, timeout=5.0):
        return self.wait_for(self.transfer_in(endpoint, length), timeout)["data"]

    def wait_for(self, seqnum, timeout=5.0):
        """The reply to one request, setting aside replies to others."""
        if seqnum in self._aside:
            return self._aside.pop(seqnum)
        while True:
            reply = self.reply(timeout)
            if reply["seqnum"] == seqnum:
                return reply
            self._aside[reply["seqnum"]] = reply


def _all(sock):
    data = b""
    while True:
        part = sock.recv(4096)
        if not part:
            return data
        data += part
