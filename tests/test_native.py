"""Native mode's driver side (native.py): finding usbip-win2's command line tool,
asking it to plug the virtual controller in and out, and downloading the driver's
installer. No driver is needed here: the tool is faked."""
import hashlib
import io
import os
import socket
import tempfile
import unittest
from unittest import mock

import _support  # noqa: F401
import native
import usbip


class FakeClient:
    """Stands in for usbip.exe: records what it was asked and answers like it."""

    def __init__(self, attach=(0, "succesfully attached to port 1"), detach=(0, "")):
        self.calls = []
        self.answers = {"attach": attach, "detach": detach}

    def __call__(self, client, *args, timeout=30):
        self.calls.append(args)
        if args[0] == "attach" and "--stop" in args:
            return 0, ""
        return self.answers[args[0]]


class FindClientTests(unittest.TestCase):
    def test_the_environment_variable_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = os.path.join(tmp, "my-usbip.exe")
            open(exe, "w").close()
            with mock.patch.dict(os.environ, {"S2P_USBIP": exe}):
                self.assertEqual(native.find_client(), exe)
                self.assertTrue(native.driver_installed())

    def test_program_files_is_searched(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "USBip"))
            exe = os.path.join(tmp, "USBip", "usbip.exe")
            open(exe, "w").close()
            env = {"ProgramW6432": tmp, "ProgramFiles": os.path.join(tmp, "x86")}
            with mock.patch.dict(os.environ, env), \
                    mock.patch.object(native.shutil, "which", return_value=None):
                os.environ.pop("S2P_USBIP", None)
                self.assertEqual(native.find_client(), exe)

    def test_none_when_it_is_not_installed(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {"ProgramW6432": tmp, "ProgramFiles": tmp, "S2P_USBIP": ""}
            with mock.patch.dict(os.environ, env), \
                    mock.patch.object(native.shutil, "which", return_value=None):
                self.assertIsNone(native.find_client())
                self.assertFalse(native.driver_installed())


class ClientCommandTests(unittest.TestCase):
    def test_attach_tries_once_and_reads_the_port(self):
        fake = FakeClient(attach=(0, "succesfully attached to port 3"))
        with mock.patch.object(native, "_run", fake):
            port, output = native.attach("usbip.exe", "1-1")
        self.assertEqual(port, 3)
        self.assertIn("attached", output)
        self.assertEqual(fake.calls, [("attach", "-r", "127.0.0.1", "-b", "1-1", "--once")])

    def test_attach_failure_gives_no_port(self):
        for answer in ((1, "cannot connect to 127.0.0.1:3240"), (0, "nothing useful"),
                       (-1, "no answer from usbip.exe after 30 s")):
            with mock.patch.object(native, "_run", FakeClient(attach=answer)):
                port, output = native.attach("usbip.exe")
            self.assertIsNone(port, answer)
            self.assertEqual(output, answer[1])

    def test_forget_stops_the_drivers_own_retries(self):
        fake = FakeClient()
        with mock.patch.object(native, "_run", fake):
            native.forget("usbip.exe", "1-1")
        self.assertEqual(fake.calls, [("attach", "-r", "127.0.0.1", "-b", "1-1", "--stop")])

    def test_detach_names_the_port(self):
        fake = FakeClient()
        with mock.patch.object(native, "_run", fake):
            self.assertTrue(native.detach("usbip.exe", 2))
        self.assertEqual(fake.calls, [("detach", "-p", "2")])
        with mock.patch.object(native, "_run", FakeClient(detach=(1, "no such port"))):
            self.assertFalse(native.detach("usbip.exe", 2))

    def test_a_tool_that_cannot_be_run_is_an_answer_not_a_crash(self):
        code, output = native._run(os.path.join(tempfile.gettempdir(), "no-such-usbip.exe"),
                                   "port")
        self.assertEqual(code, -1)
        self.assertIn("could not run", output)


class NativePadTests(unittest.TestCase):
    def free_port(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            return s.getsockname()[1]

    def test_no_driver_is_said_plainly(self):
        with mock.patch.object(native, "find_client", return_value=None):
            with self.assertRaises(native.NativeError) as caught:
                native.NativePad().open()
        self.assertEqual(caught.exception.code, "driver_missing")
        self.assertIn(native.DRIVER_PAGE, str(caught.exception))

    def test_open_serves_the_pad_and_asks_the_driver_to_plug_it_in(self):
        fake = FakeClient(attach=(0, "succesfully attached to port 1"))
        with mock.patch.object(native, "_run", fake):
            pad = native.NativePad(client="usbip.exe", tcp_port=self.free_port())
            self.assertIs(pad.open(), pad)
            try:
                self.assertEqual(pad.port, 1)
                # leftovers of a crashed run are cleared before the new attach
                self.assertEqual([c[-1] for c in fake.calls], ["--stop", "--once"])
                with socket.create_connection(("127.0.0.1", pad._server.port), timeout=5):
                    pass                         # the USB/IP server is listening
                pad.set_state({"A"}, 0.5, 0, 0, 0)
                self.assertNotEqual(bytes(pad.pad.report()[3:6]), bytes(3))   # A is held
                pad.neutral()
                self.assertEqual(bytes(pad.pad.report()[3:6]), bytes(3))
            finally:
                pad.close()
        self.assertIsNone(pad.port)
        self.assertEqual([c[0] for c in fake.calls[2:]], ["detach", "attach"])
        self.assertEqual(fake.calls[-1][-1], "--stop")
        pad.close()                              # closing twice is fine

    def test_a_port_in_use_is_reported(self):
        fake = FakeClient()
        with socket.socket() as taken:
            taken.bind(("127.0.0.1", 0))
            taken.listen(1)
            port = taken.getsockname()[1]
            with mock.patch.object(native, "_run", fake):
                pad = native.NativePad(client="usbip.exe", tcp_port=port)
                with self.assertRaises(native.NativeError) as caught:
                    pad.open()
        self.assertEqual(caught.exception.code, "port_busy")
        self.assertIn(str(port), str(caught.exception))
        self.assertNotIn("--once", [c[-1] for c in fake.calls])     # the driver was not asked

    def test_a_driver_that_refuses_is_reported_with_its_own_words(self):
        fake = FakeClient(attach=(1, "usbip: error\nimport device failed: version mismatch"))
        port = self.free_port()
        with mock.patch.object(native, "_run", fake):
            pad = native.NativePad(client="usbip.exe", tcp_port=port)
            with self.assertRaises(native.NativeError) as caught:
                pad.open()
        self.assertEqual(caught.exception.code, "attach_failed")
        self.assertIn("version mismatch", str(caught.exception))
        self.assertIsNone(pad.port)
        with socket.socket() as again:           # and the server was shut again
            again.bind(("127.0.0.1", port))

    def test_default_tcp_port_is_the_usbip_one(self):
        self.assertEqual(native.NativePad()._tcp_port, usbip.PORT)


class PinnedReleaseTests(unittest.TestCase):
    def test_one_installer_per_kind_of_pc_each_with_its_hash(self):
        self.assertEqual(set(native.DRIVER_SETUPS), {"x64", "arm64"})
        for name, size, digest in native.DRIVER_SETUPS.values():
            self.assertIn(native.DRIVER_VERSION, name)
            self.assertGreater(size, 1_000_000)
            self.assertRegex(digest, r"^[0-9a-f]{64}$")
        self.assertTrue(native.DRIVER_DOWNLOAD.startswith(
            "https://github.com/vadimgrn/usbip-win2/releases/download/"))
        self.assertIn(native.DRIVER_VERSION, native.DRIVER_DOWNLOAD)


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


class DownloadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.body = b"the installer " * 1000
        setups = {"x64": ("USBip-test-x64.exe", len(self.body),
                          hashlib.sha256(self.body).hexdigest()),
                  "arm64": ("USBip-test-arm64.exe", 3, hashlib.sha256(b"arm").hexdigest())}
        patcher = mock.patch.object(native, "DRIVER_SETUPS", setups)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.requests = []

    def opener(self, body):
        def open_(request, timeout=None):
            self.requests.append(request)
            return FakeResponse(body)
        return open_

    def test_the_right_installer_for_the_machine(self):
        self.assertEqual(native.driver_setup("AMD64")[0], "USBip-test-x64.exe")
        self.assertEqual(native.driver_setup("ARM64")[0], "USBip-test-arm64.exe")
        self.assertEqual(native.driver_setup("x86_64")[0], "USBip-test-x64.exe")

    def test_a_good_download_is_kept(self):
        seen = []
        path = native.download_driver(self.tmp.name, "AMD64", opener=self.opener(self.body),
                                      progress=lambda got, total: seen.append((got, total)))
        self.assertEqual(os.path.basename(path), "USBip-test-x64.exe")
        with open(path, "rb") as f:
            self.assertEqual(f.read(), self.body)
        self.assertEqual(seen[-1], (len(self.body), len(self.body)))
        self.assertEqual(os.listdir(self.tmp.name), ["USBip-test-x64.exe"])   # no .part left
        request = self.requests[0]
        self.assertEqual(request.full_url, native.DRIVER_DOWNLOAD + "USBip-test-x64.exe")
        self.assertEqual(request.get_header("User-agent"), "Switch2ProBridge")
        self.assertEqual(len(request.header_items()), 1)        # nothing else is sent

    def test_a_file_already_there_is_not_fetched_again(self):
        first = native.download_driver(self.tmp.name, "AMD64", opener=self.opener(self.body))
        again = native.download_driver(self.tmp.name, "AMD64", opener=self.opener(b"never read"))
        self.assertEqual(first, again)
        self.assertEqual(len(self.requests), 1)

    def test_a_different_file_is_refused_and_deleted(self):
        for wrong in (self.body[:-1] + b"X",          # same size, other bytes
                      self.body[:100],                 # cut short
                      self.body + b"more"):            # longer than it should be
            with self.assertRaises(native.NativeError) as caught:
                native.download_driver(self.tmp.name, "AMD64", opener=self.opener(wrong))
            self.assertEqual(caught.exception.code, "download_mismatch")
            self.assertEqual(os.listdir(self.tmp.name), [])

    def test_a_damaged_file_left_behind_is_replaced(self):
        path = os.path.join(self.tmp.name, "USBip-test-x64.exe")
        with open(path, "wb") as f:
            f.write(b"x" * len(self.body))
        native.download_driver(self.tmp.name, "AMD64", opener=self.opener(self.body))
        with open(path, "rb") as f:
            self.assertEqual(f.read(), self.body)

    def test_no_network_is_an_error_with_the_page_to_go_to(self):
        def offline(request, timeout=None):
            raise OSError("network is unreachable")
        with self.assertRaises(native.NativeError) as caught:
            native.download_driver(self.tmp.name, "AMD64", opener=offline)
        self.assertEqual(caught.exception.code, "download_failed")
        self.assertIn(native.DRIVER_PAGE, str(caught.exception))
        self.assertEqual(os.listdir(self.tmp.name), [])


if __name__ == "__main__":
    unittest.main()
