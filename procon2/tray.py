#!/usr/bin/env python3
r"""
tray.py -- a tiny Windows notification-area (system tray) icon, pure ctypes.

Used by gui.py so closing the window hides it to the tray instead of quitting
(the bridge keeps running). No third-party packages: the icon lives on its own
thread with a hidden window and a Win32 message loop.

    icon = TrayIcon("Switch 2 Pro Controller", icon_path, on_command=handler)
    if icon.start():            # False off Windows or if the shell refuses the icon
        icon.set_menu([("show", "Open"), None, ("toggle", "Start bridge"), None, ("exit", "Exit")])
        icon.notify("Still running", "Right-click the tray icon to exit.")
        icon.set_tooltip("Switch 2 Pro -- Bluetooth connected")
        ...
        icon.stop()

on_command(key) is called on the TRAY thread -- marshal it to your UI thread. Clicking
the icon (or a notification) sends "show"; menu items send their own key.

Also here: single_instance() / signal_running_instance(), so launching the app a
second time just brings the first window back instead of creating a second pad.
"""
import ctypes
import os
import threading

if os.name == "nt":
    from ctypes import wintypes
else:  # pragma: no cover - the tray is Windows-only; keep the module importable
    wintypes = None

# ---- Win32 constants -------------------------------------------------------
WM_NULL = 0x0000
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
WM_CONTEXTMENU = 0x007B
WM_APP = 0x8000
WM_TRAY = WM_APP + 1          # our tray callback message
NIN_BALLOONUSERCLICK = 0x0405

NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_INFO = 0x01, 0x02, 0x04, 0x10
NIIF_INFO = 0x01

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x10
SM_CXSMICON, SM_CYSMICON = 49, 50
IDI_APPLICATION = 32512

MF_STRING, MF_SEPARATOR = 0x0000, 0x0800
TPM_RIGHTBUTTON, TPM_NONOTIFY, TPM_RETURNCMD = 0x0002, 0x0080, 0x0100

SW_RESTORE = 9
ERROR_ALREADY_EXISTS = 183

CLASS_NAME = "Switch2ProBridgeTray"
SHOW_MESSAGE = "Switch2ProBridge.ShowWindow"     # registered message: "bring the window back"
MUTEX_NAME = "Switch2ProBridge.SingleInstance"

DEFAULT_MENU = (("show", "Show window"), None, ("exit", "Exit"))


def _structs():
    """Build the Win32 types lazily (ctypes.wintypes is Windows-only)."""
    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT,
                                 wintypes.WPARAM, wintypes.LPARAM)

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", WNDPROC),
                    ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                    ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                    ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                    ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR)]

    class GUID(ctypes.Structure):
        _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort),
                    ("Data3", ctypes.c_ushort), ("Data4", ctypes.c_ubyte * 8)]

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND),
                    ("uID", wintypes.UINT), ("uFlags", wintypes.UINT),
                    ("uCallbackMessage", wintypes.UINT), ("hIcon", wintypes.HICON),
                    ("szTip", ctypes.c_wchar * 128), ("dwState", wintypes.DWORD),
                    ("dwStateMask", wintypes.DWORD), ("szInfo", ctypes.c_wchar * 256),
                    ("uTimeoutOrVersion", wintypes.UINT), ("szInfoTitle", ctypes.c_wchar * 64),
                    ("dwInfoFlags", wintypes.DWORD), ("guidItem", GUID),
                    ("hBalloonIcon", wintypes.HICON)]

    return LRESULT, WNDPROC, WNDCLASSW, NOTIFYICONDATAW


def _bind(LRESULT, WNDPROC, WNDCLASSW, NOTIFYICONDATAW):
    """Declare argtypes/restypes so handles survive on 64-bit Python."""
    u, s, k = ctypes.windll.user32, ctypes.windll.shell32, ctypes.windll.kernel32
    W = wintypes
    u.DefWindowProcW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
    u.DefWindowProcW.restype = LRESULT
    u.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
    u.RegisterClassW.restype = W.ATOM
    u.CreateWindowExW.argtypes = [W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, ctypes.c_int,
                                  ctypes.c_int, ctypes.c_int, ctypes.c_int, W.HWND,
                                  W.HMENU, W.HINSTANCE, W.LPVOID]
    u.CreateWindowExW.restype = W.HWND
    u.DestroyWindow.argtypes = [W.HWND]
    u.PostMessageW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
    u.GetMessageW.argtypes = [ctypes.POINTER(W.MSG), W.HWND, W.UINT, W.UINT]
    u.GetMessageW.restype = ctypes.c_int
    u.TranslateMessage.argtypes = [ctypes.POINTER(W.MSG)]
    u.DispatchMessageW.argtypes = [ctypes.POINTER(W.MSG)]
    u.DispatchMessageW.restype = LRESULT
    u.PostQuitMessage.argtypes = [ctypes.c_int]
    u.RegisterWindowMessageW.argtypes = [W.LPCWSTR]
    u.RegisterWindowMessageW.restype = W.UINT
    u.LoadImageW.argtypes = [W.HINSTANCE, W.LPCWSTR, W.UINT, ctypes.c_int, ctypes.c_int, W.UINT]
    u.LoadImageW.restype = W.HANDLE
    u.LoadIconW.argtypes = [W.HINSTANCE, ctypes.c_void_p]
    u.LoadIconW.restype = W.HICON
    u.DestroyIcon.argtypes = [W.HICON]
    u.GetSystemMetrics.argtypes = [ctypes.c_int]
    u.CreatePopupMenu.restype = W.HMENU
    u.AppendMenuW.argtypes = [W.HMENU, W.UINT, ctypes.c_size_t, W.LPCWSTR]
    u.SetMenuDefaultItem.argtypes = [W.HMENU, W.UINT, W.UINT]
    u.TrackPopupMenu.argtypes = [W.HMENU, W.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                 W.HWND, ctypes.c_void_p]
    u.TrackPopupMenu.restype = ctypes.c_int
    u.DestroyMenu.argtypes = [W.HMENU]
    u.SetForegroundWindow.argtypes = [W.HWND]
    u.GetCursorPos.argtypes = [ctypes.POINTER(W.POINT)]
    s.Shell_NotifyIconW.argtypes = [W.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
    s.Shell_NotifyIconW.restype = W.BOOL
    k.GetModuleHandleW.argtypes = [W.LPCWSTR]
    k.GetModuleHandleW.restype = W.HMODULE
    return u, s, k


class TrayIcon:
    """A notification-area icon with a Show / Exit menu and balloon notifications."""

    def __init__(self, tooltip, icon_path=None, on_command=None, menu=DEFAULT_MENU):
        self.tooltip = tooltip[:127]
        self.icon_path = icon_path
        self.on_command = on_command or (lambda key: None)
        self._menu = tuple(menu)
        self._show_message = 0
        self._hwnd = None
        self._hicon = None
        self._owns_icon = False
        self._thread = None
        self._ready = threading.Event()
        self._ok = False
        self._taskbar_created = 0
        self._user = self._shell = None

    # ---- public API (any thread) -------------------------------------------
    def start(self, timeout=3.0):
        """Show the icon. Returns True once it is in the tray, False if unavailable."""
        if os.name != "nt":
            return False
        self._thread = threading.Thread(target=self._run, name="tray", daemon=True)
        self._thread.start()
        self._ready.wait(timeout)
        return self._ok

    def notify(self, title, message):
        """Show a balloon / toast from the tray icon."""
        if not self._ok:
            return False
        nid = self._nid(NIF_INFO)
        nid.szInfoTitle = title[:63]
        nid.szInfo = message[:255]
        nid.dwInfoFlags = NIIF_INFO
        return bool(self._shell.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid)))

    def set_tooltip(self, text):
        self.tooltip = text[:127]
        if not self._ok:
            return False
        nid = self._nid(NIF_TIP)
        nid.szTip = self.tooltip
        return bool(self._shell.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid)))

    def set_menu(self, items):
        """items: (key, label) pairs, None for a separator. The first item is the default."""
        self._menu = tuple(items)

    def stop(self):
        """Remove the icon and end the tray thread."""
        hwnd = self._hwnd
        if hwnd and self._user:
            self._user.PostMessageW(hwnd, WM_CLOSE, 0, 0)
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(2.0)

    # ---- tray thread -------------------------------------------------------
    def _nid(self, flags):
        nid = self._NID()
        nid.cbSize = ctypes.sizeof(self._NID)
        nid.hWnd = self._hwnd
        nid.uID = 1
        nid.uFlags = flags
        return nid

    def _add_icon(self):
        nid = self._nid(NIF_MESSAGE | NIF_ICON | NIF_TIP)
        nid.uCallbackMessage = WM_TRAY
        nid.hIcon = self._hicon
        nid.szTip = self.tooltip
        return bool(self._shell.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)))

    def _load_icon(self):
        u = self._user
        if self.icon_path and os.path.isfile(self.icon_path):
            h = u.LoadImageW(None, self.icon_path, IMAGE_ICON,
                             u.GetSystemMetrics(SM_CXSMICON), u.GetSystemMetrics(SM_CYSMICON),
                             LR_LOADFROMFILE)
            if h:
                self._owns_icon = True
                return h
        return u.LoadIconW(None, ctypes.c_void_p(IDI_APPLICATION))

    def _show_menu(self):
        u = self._user
        menu = u.CreatePopupMenu()
        keys, cmd = {}, 0
        try:
            for it in self._menu:
                if it is None:
                    u.AppendMenuW(menu, MF_SEPARATOR, 0, None)
                else:
                    ident = len(keys) + 1
                    keys[ident] = it[0]
                    u.AppendMenuW(menu, MF_STRING, ident, it[1])
            if keys:
                u.SetMenuDefaultItem(menu, 1, 0)
            pt = wintypes.POINT()
            u.GetCursorPos(ctypes.byref(pt))
            u.SetForegroundWindow(self._hwnd)   # so the menu closes when you click away
            cmd = u.TrackPopupMenu(menu, TPM_RIGHTBUTTON | TPM_RETURNCMD | TPM_NONOTIFY,
                                   pt.x, pt.y, 0, self._hwnd, None)
            u.PostMessageW(self._hwnd, WM_NULL, 0, 0)
        finally:
            u.DestroyMenu(menu)
        if cmd in keys:
            self.on_command(keys[cmd])

    def _wndproc(self, hwnd, msg, wparam, lparam):
        try:
            if msg == WM_TRAY:
                event = lparam & 0xFFFF
                if event in (WM_LBUTTONUP, WM_LBUTTONDBLCLK, NIN_BALLOONUSERCLICK):
                    self.on_command("show")
                elif event in (WM_RBUTTONUP, WM_CONTEXTMENU):
                    self._show_menu()
                return 0
            if self._show_message and msg == self._show_message:
                self.on_command("show")     # a second launch asked us to come forward
                return 0
            if self._taskbar_created and msg == self._taskbar_created:
                self._add_icon()            # Explorer restarted: put the icon back
                return 0
            if msg == WM_CLOSE:
                self._user.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                nid = self._nid(0)
                self._shell.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
                self._ok = False
                self._user.PostQuitMessage(0)
                return 0
        except Exception:
            pass
        return self._user.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _run(self):
        try:
            LRESULT, WNDPROC, WNDCLASSW, NID = _structs()
            self._NID = NID
            self._user, self._shell, kernel = _bind(LRESULT, WNDPROC, WNDCLASSW, NID)
            u = self._user
            hinst = kernel.GetModuleHandleW(None)
            self._proc = WNDPROC(self._wndproc)     # keep a reference: ctypes callback
            wc = WNDCLASSW()
            wc.lpfnWndProc = self._proc
            wc.hInstance = hinst
            wc.lpszClassName = CLASS_NAME
            u.RegisterClassW(ctypes.byref(wc))   # 0 if already registered: fine
            self._taskbar_created = u.RegisterWindowMessageW("TaskbarCreated")
            self._show_message = u.RegisterWindowMessageW(SHOW_MESSAGE)
            # a normal (never shown) top-level window: message-only windows can't
            # own the popup menu properly
            self._hwnd = u.CreateWindowExW(0, CLASS_NAME, CLASS_NAME, 0, 0, 0, 0, 0,
                                           None, None, hinst, None)
            if not self._hwnd:
                raise OSError("CreateWindowExW failed")
            self._hicon = self._load_icon()
            self._ok = self._add_icon()
        except Exception:
            self._ok = False
        finally:
            self._ready.set()
        if not self._ok:
            if self._hwnd:
                self._user.DestroyWindow(self._hwnd)
            return
        msg = wintypes.MSG()
        while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            u.TranslateMessage(ctypes.byref(msg))
            u.DispatchMessageW(ctypes.byref(msg))
        if self._owns_icon and self._hicon:
            u.DestroyIcon(self._hicon)
        self._hwnd = None


# ---- single instance -------------------------------------------------------
_mutex_handle = None     # kept for the life of the process


def single_instance():
    """True if this is the only running copy of the app (always True off Windows)."""
    global _mutex_handle
    if os.name != "nt":
        return True
    try:
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        k.CreateMutexW.restype = wintypes.HANDLE
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = k.CreateMutexW(None, False, MUTEX_NAME)
        if handle and ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
            k.CloseHandle(handle)
            return False
        _mutex_handle = handle
        return True
    except Exception:
        return True          # never block startup because the check itself failed


def signal_running_instance(window_title=None):
    """Ask the copy that is already running to show its window. True if it was reached."""
    if os.name != "nt":
        return False
    try:
        u = ctypes.WinDLL("user32")
        u.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        u.FindWindowW.restype = wintypes.HWND
        u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
        u.RegisterWindowMessageW.restype = wintypes.UINT
        u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        u.SetForegroundWindow.argtypes = [wintypes.HWND]
        hwnd = u.FindWindowW(CLASS_NAME, None)
        if hwnd:
            return bool(u.PostMessageW(hwnd, u.RegisterWindowMessageW(SHOW_MESSAGE), 0, 0))
        if window_title:                       # no tray there: raise the window directly
            hwnd = u.FindWindowW(None, window_title)
            if hwnd:
                u.ShowWindow(hwnd, SW_RESTORE)
                u.SetForegroundWindow(hwnd)
                return True
    except Exception:
        pass
    return False
