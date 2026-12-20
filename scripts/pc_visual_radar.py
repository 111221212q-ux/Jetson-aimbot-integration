"""Show capture and tracking status in a plain desktop window.

The window is an ordinary task-window-free border frame at a fixed corner of the
primary work area. It is never raised above other windows and it hides itself
while a foreground window owns the whole monitor, so no window of this program
is on screen while a game is in front. It identifies nothing by process name:
the only foreground fact it reads is whether the window covers the monitor it
sits on.
"""

import argparse
import ctypes
from ctypes import wintypes as w
import json
from threading import Event, Thread
import time
import tkinter as tk
import urllib.request


SEGMENTS = 9
WIDTH, HEIGHT = 540, 46
EDGE_INSET = 24
BACKGROUND, ON, OFF = '#17252d', '#58edff', '#18333a'
STATUS = {
    'disabled': ('状态 · 未启用', '#c1cbd3'),
    'off': ('状态 · 已关闭', '#c1cbd3'),
    'paused': ('状态 · 已暂停', '#ffcf84'),
    'waiting': ('状态 · 等待中', '#ffcf84'),
    'tracking': ('状态 · 运行中', '#58edff'),
    'unavailable': ('状态 · 未连接', '#c1cbd3'),
}
REFRESH_MS = 33
POLL_SECONDS = 0.05
FRESH_SECONDS = 0.15
MONITOR_DEFAULTTOPRIMARY = 1
MONITOR_DEFAULTTONEAREST = 2


class MONITORINFO(ctypes.Structure):
    _fields_ = [('cbSize', w.DWORD), ('rcMonitor', w.RECT), ('rcWork', w.RECT),
                ('dwFlags', w.DWORD)]


def windows_api(dll, name, result, *parameters):
    fn = getattr(dll, name)
    fn.restype, fn.argtypes = result, parameters
    return fn


class Windows:
    def __init__(self):
        user = ctypes.WinDLL('user32', use_last_error=True)
        api = lambda name, result, *args: windows_api(user, name, result, *args)
        api('SetProcessDpiAwarenessContext', w.BOOL, ctypes.c_void_p)(ctypes.c_void_p(-4))
        self.foreground = api('GetForegroundWindow', w.HWND)
        self.rect = api('GetClientRect', w.BOOL, w.HWND, ctypes.POINTER(w.RECT))
        self.monitor = api('MonitorFromWindow', ctypes.c_void_p, w.HWND, w.DWORD)
        self.monitor_info = api('GetMonitorInfoW', w.BOOL, ctypes.c_void_p,
                                ctypes.POINTER(MONITORINFO))
        self.root = api('GetAncestor', w.HWND, w.HWND, w.UINT)
        self.get_style = api('GetWindowLongW', w.LONG, w.HWND, ctypes.c_int)
        self.set_style = api('SetWindowLongW', w.LONG, w.HWND, ctypes.c_int, w.LONG)
        self.position = api('SetWindowPos', w.BOOL, w.HWND, w.HWND, ctypes.c_int,
                            ctypes.c_int, ctypes.c_int, ctypes.c_int, w.UINT)

    def _info(self, hwnd, flag):
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        monitor = self.monitor(hwnd, flag)
        if monitor and self.monitor_info(monitor, ctypes.byref(info)):
            return info
        return None

    def covers_monitor(self, hwnd):
        """True when the window's client area is at least its monitor's full size."""
        if not hwnd:
            return False
        info, rect = self._info(hwnd, MONITOR_DEFAULTTONEAREST), w.RECT()
        if info is None or not self.rect(hwnd, ctypes.byref(rect)):
            return False
        return ((rect.right - rect.left) >= info.rcMonitor.right - info.rcMonitor.left and
                (rect.bottom - rect.top) >= info.rcMonitor.bottom - info.rcMonitor.top)

    def work_area(self):
        info = self._info(w.HWND(0), MONITOR_DEFAULTTOPRIMARY)
        return None if info is None else info.rcWork

    def corner(self):
        """Bottom-right corner of the primary work area, away from the taskbar."""
        work = self.work_area()
        if work is None:
            return None
        return work.right - WIDTH - EDGE_INSET, work.bottom - HEIGHT - EDGE_INSET


class Strip:
    def __init__(self, root, windows):
        self.win = windows
        self.window = tk.Toplevel(root)
        self.window.withdraw()
        self.window.overrideredirect(True)
        self.window.geometry(f'{WIDTH}x{HEIGHT}')
        canvas = tk.Canvas(self.window, width=WIDTH, height=HEIGHT, bg=BACKGROUND,
                           highlightthickness=0, borderwidth=0)
        canvas.pack()
        self.canvas = canvas
        cell = WIDTH // SEGMENTS
        self.bars = [canvas.create_rectangle(i*cell+2, 8, (i+1)*cell-2, 12, fill=OFF, width=0)
                     for i in range(SEGMENTS)]
        self.status_text = canvas.create_text(WIDTH//2, 30, font=('Microsoft YaHei UI', 11, 'bold'),
                                              state='hidden')
        self.window.update_idletasks()
        self.hwnd = windows.root(self.window.winfo_id(), 2)
        if not self.hwnd:
            raise RuntimeError('Cannot get status window handle')
        # Tool window only: no taskbar button and no activation, so the window
        # stays an ordinary toplevel.
        styles = 0x80 | 0x08000000
        windows.set_style(self.hwnd, -20, windows.get_style(self.hwnd, -20) | styles)
        self.visible = False
        self.mask = None
        self.hip = None

    def draw(self, mask, hip, visible):
        if not visible:
            if self.visible:
                self.window.withdraw()
                self.visible = False
            return
        if not self.visible:
            location = self.win.corner()
            if location is None:
                return
            x, y = location
            self.window.geometry(f'{WIDTH}x{HEIGHT}+{x}+{y}')
            self.window.deiconify()
            # SWP_NOACTIVATE keeps focus with the foreground window.
            self.win.position(self.hwnd, w.HWND(-2), x, y, WIDTH, HEIGHT, 0x0010)
            self.visible = True
        if mask != self.mask:
            for i, bar in enumerate(self.bars):
                self.canvas.itemconfigure(bar, fill=ON if mask & (1 << i) else OFF)
            self.mask = mask
        if hip != self.hip:
            if hip:
                label, color = STATUS[hip]
                self.canvas.itemconfigure(self.status_text, text=label, fill=color, state='normal')
            else:
                self.canvas.itemconfigure(self.status_text, state='hidden')
            self.hip = hip


def run(host, seconds):
    windows = Windows()
    root = tk.Tk()
    root.withdraw()
    strip = Strip(root, windows)
    stop = Event()
    latest = None
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    url = f'http://{host}/api/visual-radar'

    def fetch():
        nonlocal latest
        while not stop.is_set():
            started = time.monotonic()
            try:
                with opener.open(url, timeout=FRESH_SECONDS) as response:
                    data = json.loads(response.read(256))
                mask = data.get('mask')
                hip = data.get('hip')
                latest = (mask if type(mask) is int and 0 <= mask < 1 << SEGMENTS else None,
                          hip if hip in STATUS else None, started)
            except (OSError, ValueError, AttributeError, TypeError):
                latest = None
            stop.wait(POLL_SECONDS)

    def tick():
        sample = latest
        fresh = sample is not None and time.monotonic() - sample[2] < FRESH_SECONDS
        mask, hip = sample[:2] if fresh else (0, None)
        covered = windows.covers_monitor(windows.foreground())
        strip.draw(mask or 0, hip, not covered)
        root.after(REFRESH_MS, tick)

    Thread(target=fetch, daemon=True).start()
    if seconds:
        root.after(round(seconds * 1000), root.quit)
    root.after(0, tick)
    try:
        root.mainloop()
    finally:
        stop.set()
        root.destroy()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', default='192.168.55.1:8765')
    parser.add_argument('--seconds', type=float, default=0)
    args = parser.parse_args()
    run(args.host, args.seconds)
