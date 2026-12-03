"""The USB/IP server: a host's driver can list the device, take it, and run transfers."""
import socket
import struct
import time
import unittest

import _support  # noqa: F401
import usbip
from _usbip_client import Client, setup_packet

DEVICE = bytes.fromhex("12010002000000403412785601020102" "0301")
CONFIG = bytes.fromhex("0902200001010080fa"            # one interface, 250... 500 mA
                       "0904000002ff010200"            # interface 0: vendor FF/01/02
                       "07058103400004"                # interrupt IN 0x81
                       "07050202400000")               # bulk OUT 0x02


class Gadget(usbip.Device):
    device_descriptor = DEVICE
    config_descriptor = CONFIG
    strings = {1: "Maker", 2: "Gadget", 3: "SN1"}

    def __init__(self):
        self.written = []
        self.events = []

    def attached(self, link):
        super().attached(link)
        self.events.append("attached")

    def detached(self):
        super().detached()
        self.events.append("detached")

    def out(self, endpoint, data):
        self.written.append((endpoint, data))

    def control(self, setup, data):
        request_type, request = setup[0], setup[1]
        if request_type == 0xC0 and request == 0x42:
            return b"vendor says hello"
        if request_type == 0x40 and request == 0x43:
            self.written.append(("control", data))
            return b""
        if request_type == 0xC0 and request == 0x44:
            raise RuntimeError("a bug in the device")
        return None


def wait_until(condition, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.005)
    return condition()


class ServerCase(unittest.TestCase):
    def setUp(self):
        self.device = Gadget()
        self.server = usbip.Server(self.device, port=0).start()
        self.addCleanup(self.server.close)
        self.client = Client(self.server.port)
        self.addCleanup(self.client.close)

    def attach(self):
        status, record = self.client.attach()
        self.assertEqual(status, 0)
        self.assertTrue(wait_until(lambda: self.device.link is not None))
        return record


class ListAndImportTests(ServerCase):
    def test_listens_on_this_computer_only(self):
        self.assertEqual(self.server._listener.getsockname()[0], "127.0.0.1")

    def test_lists_the_device(self):
        reply = self.client.devlist()
        version, code, status, count = struct.unpack_from(">HHII", reply)
        self.assertEqual((version, code, status, count), (0x0111, 0x0005, 0, 1))
        self.assertEqual(len(reply), 12 + 312 + 4)             # one interface record
        record = reply[12:12 + 312]
        self.assertEqual(record[256:288].rstrip(b"\0"), b"1-1")
        busnum, devnum, speed, vendor, product, release = struct.unpack_from(
            ">IIIHHH", record, 288)
        self.assertEqual((busnum, devnum, speed), (1, 1, usbip.SPEED_FULL))
        self.assertEqual((vendor, product, release), (0x1234, 0x5678, 0x0201))
        self.assertEqual(tuple(record[306:312]), (0, 0, 0, 1, 1, 1))   # ... 1 config, 1 interface
        self.assertEqual(reply[-4:], bytes([0xFF, 0x01, 0x02, 0x00]))

    def test_import_gives_the_device_record(self):
        record = self.attach()
        self.assertEqual(len(record), 312)
        self.assertEqual(struct.unpack_from(">HH", record, 300), (0x1234, 0x5678))
        self.assertEqual(self.device.events, ["attached"])
        self.assertTrue(self.server.attached)

    def test_refuses_an_unknown_bus_id(self):
        status, record = self.client.attach("9-9")
        self.assertEqual((status, record), (1, b""))
        self.assertFalse(self.server.attached)

    def test_one_host_at_a_time(self):
        self.attach()
        other = Client(self.server.port)
        self.addCleanup(other.close)
        self.assertEqual(other.attach()[0], 1)
        self.assertEqual(struct.unpack_from(">I", other.devlist(), 8)[0], 0)   # nothing on offer

    def test_the_device_is_free_again_when_the_host_goes(self):
        self.attach()
        self.client.close()
        self.assertTrue(wait_until(lambda: not self.server.attached))
        self.assertTrue(wait_until(lambda: self.device.events == ["attached", "detached"]))
        self.assertIsNone(self.device.link)
        again = Client(self.server.port)
        self.addCleanup(again.close)
        self.assertEqual(again.attach()[0], 0)

    def test_hangs_up_on_other_protocols(self):
        with socket.create_connection(("127.0.0.1", self.server.port), timeout=5) as sock:
            sock.sendall(b"GET / HTTP/1.0\r\n\r\n")
            try:
                self.assertEqual(sock.recv(100), b"")
            except ConnectionResetError:
                pass                                   # hung up, the abrupt way

    def test_closing_the_server_unplugs_the_device(self):
        self.attach()
        self.server.close()
        self.assertTrue(wait_until(lambda: self.device.events == ["attached", "detached"]))
        with self.assertRaises((EOFError, OSError)):
            self.client.read_in(1, timeout=2)


class CloseTests(unittest.TestCase):
    def test_the_port_is_free_as_soon_as_the_server_is_closed(self):
        server = usbip.Server(Gadget(), port=0).start()
        port = server.port
        server.close()
        again = usbip.Server(Gadget(), port=port).start()     # OSError if still taken
        again.close()


class ControlTests(ServerCase):
    def setUp(self):
        super().setUp()
        self.attach()

    def test_descriptors(self):
        c = self.client
        self.assertEqual(c.control_in(0x80, 6, 0x0100, 0, 18), DEVICE)
        self.assertEqual(c.control_in(0x80, 6, 0x0100, 0, 8), DEVICE[:8])      # as hosts first ask
        self.assertEqual(c.control_in(0x80, 6, 0x0200, 0, 9), CONFIG[:9])
        self.assertEqual(c.control_in(0x80, 6, 0x0200, 0, 255), CONFIG)
        self.assertEqual(c.control_in(0x80, 6, 0x0300, 0, 255), bytes([4, 3, 0x09, 0x04]))
        self.assertEqual(c.control_in(0x80, 6, 0x0302, 0x0409, 255),
                         bytes([14, 3]) + "Gadget".encode("utf-16-le"))

    def test_what_the_device_lacks_stalls(self):
        c = self.client
        self.assertIsNone(c.control_in(0x80, 6, 0x0309, 0x0409, 255))          # no such string
        self.assertIsNone(c.control_in(0x80, 6, 0x0600, 0, 10))                # device qualifier
        self.assertIsNone(c.control_in(0xC0, 0x99, 0, 0, 16))                  # unknown vendor
        reply = c.wait_for(c.transfer_in(0, 16, setup=setup_packet(0xC0, 0x99, 0, 0, 16)))
        self.assertEqual((reply["status"], reply["actual"]), (-usbip.EPIPE, 0))

    def test_a_bug_in_the_device_reads_as_a_stall(self):
        self.assertIsNone(self.client.control_in(0xC0, 0x44, 0, 0, 16))
        self.assertEqual(self.client.control_in(0xC0, 0x42, 0, 0, 64), b"vendor says hello")

    def test_setting_up(self):
        c = self.client
        self.assertEqual(c.control_out(0x00, 9, 1), 0)                         # set configuration
        self.assertEqual(c.control_in(0x80, 8, 0, 0, 1), b"\x01")
        self.assertEqual(c.control_in(0x80, 0, 0, 0, 2), b"\x00\x00")          # status
        self.assertEqual(c.control_out(0x01, 11, 0, 0), 0)                     # set interface

    def test_vendor_requests_reach_the_device(self):
        c = self.client
        self.assertEqual(c.control_in(0xC0, 0x42, 0, 0, 6), b"vendor")         # cut to wLength
        self.assertEqual(c.control_out(0x40, 0x43, data=b"payload"), 0)
        self.assertEqual(self.device.written, [("control", b"payload")])


class TransferTests(ServerCase):
    def setUp(self):
        super().setUp()
        self.attach()
        self.link = self.device.link

    def test_writes_reach_the_device(self):
        reply = self.client.write(2, b"\x03\x91hello")
        self.assertEqual((reply["status"], reply["actual"]), (0, 7))
        self.assertEqual(self.device.written, [(2, b"\x03\x91hello")])

    def test_a_read_waits_for_the_device(self):
        seqnum = self.client.transfer_in(1, 64)
        self.assertTrue(wait_until(lambda: self.link.waiting_on(1) == 1))
        with self.assertRaises(socket.timeout):
            self.client.reply(timeout=0.05)
        self.assertTrue(self.link.send_in(1, b"report", keep=False))
        reply = self.client.wait_for(seqnum)
        self.assertEqual((reply["status"], reply["data"]), (0, b"report"))

    def test_queued_data_answers_the_next_read(self):
        self.assertTrue(self.link.send_in(1, b"first"))
        self.assertTrue(self.link.send_in(1, b"second"))
        self.assertEqual(self.client.read_in(1), b"first")
        self.assertEqual(self.client.read_in(1), b"second")

    def test_a_stale_report_is_dropped_when_nobody_is_reading(self):
        self.assertFalse(self.link.send_in(1, b"old", keep=False))
        seqnum = self.client.transfer_in(1, 64)
        self.assertTrue(wait_until(lambda: self.link.waiting_on(1) == 1))
        self.link.send_in(1, b"new", keep=False)
        self.assertEqual(self.client.wait_for(seqnum)["data"], b"new")

    def test_a_long_reply_is_split_across_reads(self):
        reply = bytes(range(80))
        self.link.send_in(1, reply)
        self.assertEqual(self.client.read_in(1, 64), reply[:64])
        self.assertEqual(self.client.read_in(1, 64), reply[64:])
        # and the same when the reads were already waiting
        first, second = self.client.transfer_in(1, 64), self.client.transfer_in(1, 64)
        self.assertTrue(wait_until(lambda: self.link.waiting_on(1) == 2))
        self.link.send_in(1, reply)
        self.assertEqual(self.client.wait_for(first)["data"], reply[:64])
        self.assertEqual(self.client.wait_for(second)["data"], reply[64:])

    def test_reads_are_answered_in_order(self):
        seqnums = [self.client.transfer_in(1, 64) for _ in range(3)]
        self.assertTrue(wait_until(lambda: self.link.waiting_on(1) == 3))
        for n in range(3):
            self.link.send_in(1, bytes([n]), keep=False)
        self.assertEqual([self.client.wait_for(s)["data"] for s in seqnums],
                         [b"\x00", b"\x01", b"\x02"])

    def test_frame_fields_are_echoed(self):
        seqnum = self.client.transfer_in(1, 8, start_frame=-1, packets=0)
        self.assertTrue(wait_until(lambda: self.link.waiting_on(1) == 1))
        self.link.send_in(1, b"x")
        reply = self.client.wait_for(seqnum)
        self.assertEqual((reply["start_frame"], reply["packets"]), (-1, 0))
        reply = self.client.write(2, b"y")
        self.assertEqual((reply["start_frame"], reply["packets"]), (0, -1))

    def test_a_cancelled_read_is_never_answered(self):
        victim = self.client.transfer_in(1, 64)
        self.assertTrue(wait_until(lambda: self.link.waiting_on(1) == 1))
        unlink = self.client.unlink(victim)
        reply = self.client.reply()
        self.assertEqual((reply["command"], reply["seqnum"], reply["status"]),
                         (usbip.RET_UNLINK, unlink, -usbip.ECONNRESET))
        self.assertEqual(self.link.waiting_on(1), 0)
        self.assertFalse(self.link.send_in(1, b"late", keep=False))
        with self.assertRaises(socket.timeout):
            self.client.reply(timeout=0.05)

    def test_cancelling_a_finished_transfer_is_harmless(self):
        done = self.client.transfer_out(2, b"z")
        self.client.wait_for(done)
        unlink = self.client.unlink(done)
        reply = self.client.reply()
        self.assertEqual((reply["command"], reply["seqnum"], reply["status"]),
                         (usbip.RET_UNLINK, unlink, 0))

    def test_sending_after_the_host_left_does_nothing(self):
        link = self.link
        self.client.close()
        self.assertTrue(wait_until(lambda: link.closed))
        self.assertFalse(link.send_in(1, b"report"))


class DescriptorHelperTests(unittest.TestCase):
    def test_interfaces_of_a_configuration(self):
        self.assertEqual(usbip.interfaces_of(CONFIG), [(0xFF, 0x01, 0x02)])
        self.assertEqual(usbip.interfaces_of(b""), [])
        self.assertEqual(usbip.interfaces_of(b"\x00\x00\x00"), [])           # no endless loop

    def test_string_descriptor(self):
        self.assertEqual(usbip.string_descriptor("AB"), bytes([6, 3, 0x41, 0, 0x42, 0]))


if __name__ == "__main__":
    unittest.main()
