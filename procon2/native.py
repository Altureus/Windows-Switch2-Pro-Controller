#!/usr/bin/env python3
r"""
native.py -- "native" mode: Windows sees a Switch 2 Pro Controller, not an Xbox pad.

The virtual controller (ns2pro.py) is served over USB/IP (usbip.py) on this
computer only, and the usbip-win2 driver plugs it into Windows like a device on
a cable. usbip-win2 is the one thing the user has to install for this mode:
    https://github.com/vadimgrn/usbip-win2   (BSD-2-Clause, Microsoft-signed driver)

    pad = native.NativePad()
    pad.open()                      # raises NativeError with a message for the user
    pad.set_state({"A"}, lx, ly, rx, ry)
    pad.close()                     # unplugs it

download_driver() fetches the driver's installer for the control panel's
"Install driver" button, and refuses anything but the exact file named below.
"""
import hashlib
import os
import platform
import re
import shutil
import subprocess
import urllib.request

import ns2pro
import usbip

DRIVER_NAME = "usbip-win2"
DRIVER_PAGE = "https://github.com/vadimgrn/usbip-win2/releases"
# The release this program was tried with, and its two installers: file name,
# size in bytes, SHA-256. Both are signed by the driver's publisher.
DRIVER_VERSION = "0.9.8.0"
DRIVER_DOWNLOAD = "https://github.com/vadimgrn/usbip-win2/releases/download/v.0.9.8.0/"
DRIVER_SETUPS = {
    "x64": ("USBip-0.9.8.0-x64.exe", 26390744,
            "81f426741f7ee2ed991febe24a22daca8400b6ae2f171054e3fb404897e15d39"),
    "arm64": ("USBip-0.9.8.0-arm64.exe", 19158032,
              "fa5dab657380ed99d7ed953010aae79ad9be478eddfeb2d72c22309fb48bc35e"),
}
_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
_RE_PORT = re.compile(r"port\s+(\d+)", re.IGNORECASE)


class NativeError(RuntimeError):
    """Native mode could not start. str() is a sentence for the user; .code is one of
    "driver_missing", "port_busy", "attach_failed" (and, from download_driver(),
    "download_failed" or "download_mismatch")."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def find_client():
    """Path of usbip-win2's command line tool, or None if it is not installed.
    The S2P_USBIP environment variable overrides where to look."""
    candidates = [os.environ.get("S2P_USBIP")]
    for variable in ("ProgramW6432", "ProgramFiles"):
        base = os.environ.get(variable)
        if base:
            candidates.append(os.path.join(base, "USBip", "usbip.exe"))
    candidates.append(shutil.which("usbip"))
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return None


def driver_installed():
    return find_client() is not None


def driver_setup(machine=None):
    """(file name, size, SHA-256) of the driver's installer for this PC."""
    machine = (machine or platform.machine()).lower()
    return DRIVER_SETUPS["arm64" if machine in ("arm64", "aarch64") else "x64"]


def _is_the_setup(path, size, digest):
    try:
        if os.path.getsize(path) != size:
            return False
        sha = hashlib.sha256()
        with open(path, "rb") as f:
            for block in iter(lambda: f.read(1 << 16), b""):
                sha.update(block)
        return sha.hexdigest() == digest
    except OSError:
        return False


def download_driver(folder, machine=None, opener=urllib.request.urlopen, progress=None,
                    timeout=30.0):
    """Download the driver's installer into folder. -> its path.

    The file is kept only if it is byte for byte the one named in DRIVER_SETUPS;
    anything else is deleted and NativeError raised. progress(bytes so far, total)
    is called as it arrives. Nothing about the user or the PC is sent."""
    name, size, digest = driver_setup(machine)
    path = os.path.join(folder, name)
    if _is_the_setup(path, size, digest):            # left by an earlier try
        return path
    part = path + ".part"
    sha = hashlib.sha256()
    got = 0
    try:
        os.makedirs(folder, exist_ok=True)
        request = urllib.request.Request(DRIVER_DOWNLOAD + name,
                                         headers={"User-Agent": "Switch2ProBridge"})
        with opener(request, timeout=timeout) as response, open(part, "wb") as out:
            while got <= size:
                block = response.read(1 << 16)
                if not block:
                    break
                got += len(block)
                sha.update(block)
                out.write(block)
                if progress:
                    progress(min(got, size), size)
    except Exception as e:
        _remove(part)
        raise NativeError("download_failed",
                          f"The {DRIVER_NAME} driver could not be downloaded "
                          f"({type(e).__name__}: {e}). Get it from {DRIVER_PAGE}")
    if got != size or sha.hexdigest() != digest:
        _remove(part)
        raise NativeError("download_mismatch",
                          f"The download is not the {DRIVER_NAME} {DRIVER_VERSION} installer "
                          f"this app expects, so it was not opened. Get the driver from "
                          f"{DRIVER_PAGE}")
    os.replace(part, path)
    return path


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


def _run(client, *args, timeout=30):
    """-> (exit code, everything it printed). Never raises."""
    try:
        done = subprocess.run([client, *args], stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                              timeout=timeout, creationflags=_NO_WINDOW)
    except subprocess.TimeoutExpired:
        return -1, f"no answer from {os.path.basename(client)} after {timeout} s"
    except OSError as e:
        return -1, f"could not run {client}: {e}"
    return done.returncode, done.stdout.decode("utf-8", "replace").strip()


def attach(client, busid="1-1", host="127.0.0.1"):
    """Ask the driver to plug the device in. -> (its port number or None, output).
    One try only: left to itself the driver keeps retrying for two hours."""
    code, output = _run(client, "attach", "-r", host, "-b", busid, "--once")
    found = _RE_PORT.search(output)
    if code == 0 and found:
        return int(found.group(1)), output
    return None, output


def forget(client, busid="1-1", host="127.0.0.1"):
    """Stop the driver trying to get the device back. It retries by itself after a
    lost connection (a crash of this program, say), and unplugging does not stop that."""
    _run(client, "attach", "-r", host, "-b", busid, "--stop", timeout=15)


def detach(client, port):
    """Unplug by the port number attach() gave. -> True if the driver agreed."""
    code, _output = _run(client, "detach", "-p", str(port), timeout=15)
    return code == 0


class NativePad:
    """The virtual Switch 2 Pro Controller, plugged into this PC while open."""

    def __init__(self, client=None, tcp_port=usbip.PORT):
        self.pad = ns2pro.VirtualPro()
        self._client = client
        self._tcp_port = tcp_port
        self._server = None
        self.port = None                 # the driver's port number while plugged in

    def open(self):
        client = self._client or find_client()
        if not client:
            raise NativeError("driver_missing",
                              f"Native mode needs the {DRIVER_NAME} driver, which is not "
                              f"installed. Get it from {DRIVER_PAGE}")
        forget(client, self.pad.busid)               # leftovers of a run that crashed
        server = usbip.Server(self.pad, port=self._tcp_port)
        try:
            server.start()
        except OSError as e:
            raise NativeError("port_busy",
                              f"Another program is using network port {self._tcp_port}, "
                              f"which USB/IP needs ({e}).")
        port, output = attach(client, self.pad.busid)
        if port is None:
            server.close()
            raise NativeError("attach_failed",
                              f"The {DRIVER_NAME} driver did not accept the controller: "
                              + (output.splitlines()[-1] if output else "no reason given"))
        self._client, self._server, self.port = client, server, port
        return self

    @property
    def attached(self):
        """True while the driver holds the device (it lets go if it is unplugged
        from the driver's side, for example with its own tool)."""
        return bool(self._server and self._server.attached)

    def set_state(self, buttons, lx, ly, rx, ry, extra=None):
        self.pad.set_state(buttons, lx, ly, rx, ry, extra)

    def neutral(self):
        self.pad.neutral()

    def close(self):
        if self.port is not None and self._client:
            detach(self._client, self.port)
            forget(self._client, self.pad.busid)
            self.port = None
        if self._server:
            self._server.close()
            self._server = None
