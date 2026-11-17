"""Show a click-through direction strip for Nano detections on Windows."""

import argparse
import ctypes
from ctypes import wintypes as w
import json
from pathlib import Path
from threading import Event, Thread
import time
import tkinter as tk
import urllib.request


GAMES = {
    'deltaforceclient-win64-shipping.exe': 'delta-force',
    'r5apex.exe': 'apex', 'r5apex_dx12.exe': 'apex',
    'cs2.exe': 'cs2', 'valorant-win64-shipping.exe': 'valorant',
}
SEGMENTS = 9
WIDTH, HEIGHT = 540, 24
TRANSPARENT, ON, OFF = '#ff00ff', '#58edff', '#18333a'
REFRESH_MS = 33
POLL_SECONDS = 0.05
FRESH_SECONDS = 0.15


def windows_api(dll, name, result, *parameters):
    fn = getattr(dll, name)
    fn.restype, fn.argtypes = result, parameters
    return fn


class Windows:
    def __init__(self):
        user = ctypes.WinDLL('user32', use_last_error=True)
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        api = lambda name, result, *args: windows_api(user, name, result, *args)
        api('SetProcessDpiAwarenessContext', w.BOOL, ctypes.c_void_p)(ctypes.c_void_p(-4))
        self.foreground = api('GetForegroundWindow', w.HWND)
        self.owner = api('GetWindowThreadProcessId', w.DWORD, w.HWND, ctypes.POINTER(w.DWORD))
        self.rect = api('GetClientRect', w.BOOL, w.HWND, ctypes.POINTER(w.RECT))
        self.point = api('ClientToScreen', w.BOOL, w.HWND, ctypes.POINTER(w.POINT))
        self.root = api('GetAncestor', w.HWND, w.HWND, w.UINT)
        self.get_style = api('GetWindowLongW', w.LONG, w.HWND, ctypes.c_int)
        self.set_style = api('SetWindowLongW', w.LONG, w.HWND, ctypes.c_int, w.LONG)
        self.position = api('SetWindowPos', w.BOOL, w.HWND, w.HWND, ctypes.c_int,
                            ctypes.c_int, ctypes.c_int, ctypes.c_int, w.UINT)
        self.open_process = windows_api(kernel, 'OpenProcess', w.HANDLE, w.DWORD, w.BOOL, w.DWORD)
        self.query_image = windows_api(kernel, 'QueryFullProcessImageNameW', w.BOOL, w.HANDLE,
                                       w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD))
        self.close = windows_api(kernel, 'CloseHandle', w.BOOL, w.HANDLE)

    def game(self, pid):
        process = self.open_process(0x1000, False, pid)
        if process:
            try:
                image = ctypes.create_unicode_buffer(32768)
                length = w.DWORD(len(image))
                if self.query_image(process, 0, image, ctypes.byref(length)):
                    return GAMES.get(Path(image.value).name.casefold())
            finally:
                self.close(process)
        return None

    def strip_position(self, hwnd):
        rect, point = w.RECT(), w.POINT()
        if (self.rect(hwnd, ctypes.byref(rect)) and rect.right >= WIDTH and rect.bottom >= HEIGHT
                and self.point(hwnd, ctypes.byref(point))):
            return point.x + (rect.right - WIDTH) // 2, point.y + HEIGHT
        return None


class Strip:
    def __init__(self, root, windows):
        self.win = windows
        self.window = tk.Toplevel(root)
        self.window.withdraw()
        self.window.overrideredirect(True)
        self.window.attributes('-topmost', True)
        self.window.attributes('-transparentcolor', TRANSPARENT)
        self.window.geometry(f'{WIDTH}x{HEIGHT}')
        canvas = tk.Canvas(self.window, width=WIDTH, height=HEIGHT, bg=TRANSPARENT,
                           highlightthickness=0, borderwidth=0)
        canvas.pack()
        self.canvas = canvas
        cell = WIDTH // SEGMENTS
        self.bars = [canvas.create_rectangle(i*cell+2, 8, (i+1)*cell-2, 12, fill=OFF, width=0)
                     for i in range(SEGMENTS)]
        self.window.update_idletasks()
        self.hwnd = windows.root(self.window.winfo_id(), 2)
        if not self.hwnd:
            raise RuntimeError('Cannot get visual radar window handle')
        # Layered, click-through, tool window and no activation.
        styles = 0x80000 | 0x20 | 0x80 | 0x08000000
        windows.set_style(self.hwnd, -20, windows.get_style(self.hwnd, -20) | styles)
        if windows.get_style(self.hwnd, -20) & styles != styles:
            raise RuntimeError('Cannot set click-through visual radar window')
        self.location = None
        self.mask = 0

    def draw(self, location, mask):
        if not location or not mask:
            if self.location is not None:
                self.window.withdraw()
                self.location = None
            return
        if mask != self.mask:
            for i, bar in enumerate(self.bars):
                self.canvas.itemconfigure(bar, fill=ON if mask & (1 << i) else OFF)
            self.mask = mask
        if self.location != location:
            # Place and show without activating the overlay.
            if self.location is None:
                self.window.deiconify()
            if not self.win.position(self.hwnd, w.HWND(-1), *location, WIDTH, HEIGHT, 0x0010):
                raise ctypes.WinError(ctypes.get_last_error())
            self.location = location


def run(host, seconds):
    windows = Windows()
    root = tk.Tk()
    root.withdraw()
    strip = Strip(root, windows)
    stop = Event()
    latest = None
    foreground, game = (None, 0), None
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    url = f'http://{host}/api/visual-radar'

    def fetch():
        nonlocal latest
        while not stop.is_set():
            requested_game = game
            if requested_game:
                try:
                    started = time.monotonic()
                    with opener.open(url, timeout=FRESH_SECONDS) as response:
                        data = json.loads(response.read(256))
                    mask = data.get('mask')
                    if data.get('game') == requested_game and type(mask) is int and 0 <= mask < 1 << SEGMENTS:
                        latest = requested_game, mask, started
                    else:
                        latest = None
                except (OSError, ValueError, AttributeError):
                    latest = None
            else:
                latest = None
            stop.wait(POLL_SECONDS)

    def tick():
        nonlocal foreground, game
        hwnd = windows.foreground()
        pid = w.DWORD()
        if hwnd:
            windows.owner(hwnd, ctypes.byref(pid))
        key = hwnd, pid.value
        if key != foreground:
            foreground = key
            game = windows.game(pid.value)
        sample = latest
        mask = sample[1] if (sample and game == sample[0]
                             and time.monotonic() - sample[2] < FRESH_SECONDS) else 0
        strip.draw(windows.strip_position(hwnd) if mask else None, mask)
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
    parser.add_argument('--seconds', type=float, default=0, help='Optional test duration')
    args = parser.parse_args()
    run(args.host, args.seconds)
