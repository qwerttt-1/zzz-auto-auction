"""A click-through Windows overlay. The game keeps keyboard focus."""
import ctypes as ct
from ctypes import wintypes as wt
from collections import deque
import logging
import time

u = ct.WinDLL("user32", use_last_error=True)
g = ct.windll.gdi32
u.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ct.c_int,
                              ct.c_int, ct.c_int, ct.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID]
u.CreateWindowExW.restype = wt.HWND
u.SendMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
u.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ct.c_int, ct.c_int, ct.c_int, ct.c_int, wt.UINT]
g.CreateFontW.restype = wt.HFONT
g.DeleteObject.argtypes = [wt.HGDIOBJ]

controls = ct.WinDLL("comctl32", use_last_error=True)
SubclassProc = ct.WINFUNCTYPE(ct.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM,
                              ct.c_size_t, ct.c_size_t)
controls.SetWindowSubclass.argtypes = [wt.HWND, SubclassProc, ct.c_size_t, ct.c_size_t]
controls.DefSubclassProc.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
controls.DefSubclassProc.restype = ct.c_ssize_t
g.SetTextColor.argtypes = [wt.HDC, wt.COLORREF]


class ProfitOverlay:
    def __init__(self):
        self.recent = deque(maxlen=5)
        self.total = self.rounds = self.missing = 0
        self.paused = False
        self.position = None
        self.next_raise = 0.0
        self.game_active = False
        self.width = 440
        self.height = 224
        # LAYERED | TRANSPARENT | TOOLWINDOW | NOACTIVATE
        self.hwnd = u.CreateWindowExW(0x080800A0, "STATIC", "", 0x80000000,
                                      0, 0, self.width, self.height, None, None, None, None)
        if not self.hwnd:
            raise ct.WinError(ct.get_last_error())
        u.SetLayeredWindowAttributes(self.hwnd, 0, 235, 2)
        self.font = g.CreateFontW(-17, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 5, 0, "Microsoft YaHei UI")
        self.colors = {}
        self.paint_callback = SubclassProc(self.paint_field)
        if not controls.SetWindowSubclass(self.hwnd, self.paint_callback, 1, 0):
            self.close()
            raise RuntimeError("设置悬浮窗文字颜色失败")
        self.header = self.field(12, 9, 178, 27)
        self.total_field = self.field(190, 9, 238, 27)
        columns = [(12, 48), (66, 99), (176, 140), (324, 102)]
        for (x, width), title in zip(columns, ["局", "盲盒价值", "获拍者花费", "我的盈亏"]):
            self.field(x, 42, width, 22, title, right=x!=12)
        self.cells = [[self.field(x, 68+24*row, width, 23, right=x!=12)
                       for x, width in columns] for row in range(5)]
        self.footer = self.field(12, 194, self.width-24, 24)
        self.show_raise_count(2)
        self.render()
        self.update(None)

    def show_raise_count(self, count):
        u.SetWindowTextW(self.footer, f"加价 {count} 次   F7 减 / F8 加    F9 暂停/继续    F10 退出")

    def field(self, x, y, width, height, text="", right=False):
        hwnd = u.CreateWindowExW(0, "STATIC", text, 0x50000000 | (2 if right else 0),
                                 x, y, width, height, self.hwnd, None, None, None)
        u.SendMessageW(hwnd, 0x30, self.font, 1)
        return hwnd

    def paint_field(self, hwnd, message, wparam, lparam, subclass_id, ref_data):
        brush = controls.DefSubclassProc(hwnd, message, wparam, lparam)
        if message == 0x0138 and lparam in self.colors:  # WM_CTLCOLORSTATIC
            g.SetTextColor(wparam, self.colors[lparam])
        return brush

    def profit_color(self, hwnd, amount):
        if amount:
            # COLORREF encodes red in the least significant byte.
            self.colors[hwnd] = 0x397500 if amount > 0 else 0x2828BF
        else:
            self.colors.pop(hwnd, None)

    def render(self):
        status = "已暂停" if self.paused else ("运行中" if self.game_active else "等待游戏")
        qualifier = f"（缺 {self.missing} 局）" if self.missing else ""
        u.SetWindowTextW(self.header, f"{status}     本次总盈亏")
        self.profit_color(self.total_field, self.total)
        u.SetWindowTextW(self.total_field, f"{self.total:+,}{qualifier}")
        for index, cells in enumerate(self.cells):
            profit = None
            values = ["", "", "", ""]
            if index < len(self.recent):
                number, result, won = self.recent[-1-index]
                values = [str(number), "—", "—", "未读到"]
                if result is not None:
                    value, cost, profit = result
                    winner = "（我）" if won else ""
                    values = [str(number), f"{value:,}", f"{winner}{cost:,}", f"{profit:+,}"]
            self.profit_color(cells[-1], profit)
            for hwnd, value in zip(cells, values):
                u.SetWindowTextW(hwnd, value)

    def record(self, result, won=None):
        self.rounds += 1
        if result is None:
            self.missing += 1
        else:
            self.total += result[2]
        self.recent.append((self.rounds, result, won))
        self.render()

    def update(self, window):
        changed = self.game_active != bool(window)
        if changed:
            self.game_active = bool(window)
            self.render()
        pos = (window[1][0]+45, window[1][1]+330) if window else self.position or (45, 330)
        now = time.monotonic()
        if changed or pos != self.position or now >= self.next_raise:
            if not u.SetWindowPos(self.hwnd, -1, *pos, self.width, self.height, 0x50):
                raise ct.WinError(ct.get_last_error())
            # Refresh the layered window and its child labels after the game changes foreground.
            u.RedrawWindow(self.hwnd, None, None, 0x185)  # INVALIDATE | ERASE | ALLCHILDREN | UPDATENOW
            if pos != self.position:
                logging.getLogger("auction").info("显示悬浮窗：位置 %s，尺寸 %dx%d", pos, self.width, self.height)
            self.position = pos
            self.next_raise = now + 1.0
        msg = wt.MSG()
        while u.PeekMessageW(ct.byref(msg), None, 0, 0, 1):
            u.TranslateMessage(ct.byref(msg))
            u.DispatchMessageW(ct.byref(msg))

    def close(self):
        u.DestroyWindow(self.hwnd)
        g.DeleteObject(self.font)
