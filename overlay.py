"""An interactive Windows overlay. The game keeps keyboard focus."""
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
        self.rounds = 0
        self.start_balance = self.balance = None
        self.paused = False
        self.position = None
        self.next_raise = 0.0
        self.game_active = False
        self.width = 440
        self.height = 317
        self.counts = [0, 2]
        self.buttons = {}
        self.exit_requested = False
        self.dragged = False
        self.drag_anchor = None
        # TOPMOST | LAYERED | TOOLWINDOW | NOACTIVATE
        self.hwnd = u.CreateWindowExW(0x08080088, "STATIC", "", 0x80000000,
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
        self.label_hit_test = SubclassProc(self.pass_label_mouse)
        self.header = self.field(12, 9, 178, 27)
        self.start_field = self.field(12, 37, 415, 24)
        self.total_field = self.field(190, 9, 238, 27)
        columns = [(12, 48), (66, 99), (176, 140), (324, 102)]
        for (x, width), title in zip(columns, ["局", "盲盒价值", "获拍者花费", "我的盈亏"]):
            self.field(x, 70, width, 22, title, right=x!=12)
        self.cells = [[self.field(x, 96+24*row, width, 23, right=x!=12)
                       for x, width in columns] for row in range(5)]
        self.count_fields = []
        for index, name in enumerate(("小加价", "大加价")):
            x = 12 + index * 165
            self.field(x, 226, 56, 24, name)
            self.button(x+57, "−", (index, -1))
            self.count_fields.append(self.field(x+87, 226, 32, 24, str(self.counts[index]), right=True))
            self.button(x+122, "+", (index, 1))
        self.button(360, "退出", "exit", 64)
        self.field(12, 263, 415, 24, "拖动顶部移动   ·   F9 暂停 / 继续   ·   F10 退出")
        self.field(12, 287, 415, 24, "请勿遮挡关键信息/按钮")
        self.render()
        self.update(None)

    def button(self, x, title, command, width=29):
        hwnd = u.CreateWindowExW(0, "BUTTON", title, 0x50000000, x, 220, width, 32,
                                 self.hwnd, None, None, None)
        u.SendMessageW(hwnd, 0x30, self.font, 1)
        self.buttons[hwnd] = command

    def field(self, x, y, width, height, text="", right=False):
        hwnd = u.CreateWindowExW(0, "STATIC", text, 0x50000000 | (2 if right else 0),
                                 x, y, width, height, self.hwnd, None, None, None)
        u.SendMessageW(hwnd, 0x30, self.font, 1)
        controls.SetWindowSubclass(hwnd, self.label_hit_test, 2, 0)
        return hwnd

    def pass_label_mouse(self, hwnd, message, wparam, lparam, subclass_id, ref_data):
        if message == 0x84:  # Let the panel receive mouse input over text.
            return -1  # HTTRANSPARENT
        return controls.DefSubclassProc(hwnd, message, wparam, lparam)

    def paint_field(self, hwnd, message, wparam, lparam, subclass_id, ref_data):
        if message == 0x111 and lparam in self.buttons and wparam >> 16 == 0:
            command = self.buttons[lparam]
            if command == "exit":
                self.exit_requested = True
            else:
                index, delta = command
                self.counts[index] = max(0, self.counts[index]+delta)
                u.SetWindowTextW(self.count_fields[index], str(self.counts[index]))
            return 0
        if message == 0x84:
            return 1  # HTCLIENT, including the background of the STATIC window
        if message == 0x201:  # WM_LBUTTONDOWN on the panel, not on a button
            self.drag_anchor = (ct.c_short(lparam).value, ct.c_short(lparam >> 16).value)
            u.SetCapture(hwnd)
            return 0
        if message == 0x200 and self.drag_anchor is not None:
            rect = wt.RECT()
            u.GetWindowRect(hwnd, ct.byref(rect))
            x = rect.left + ct.c_short(lparam).value - self.drag_anchor[0]
            y = rect.top + ct.c_short(lparam >> 16).value - self.drag_anchor[1]
            self.dragged = True
            self.position = (x, y)
            u.SetWindowPos(hwnd, None, x, y, 0, 0, 0x15)  # NOSIZE | NOZORDER | NOACTIVATE
            return 0
        if message == 0x202 and self.drag_anchor is not None:
            self.drag_anchor = None
            u.ReleaseCapture()
            return 0
        if message == 0x215:  # WM_CAPTURECHANGED
            self.drag_anchor = None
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
        total = self.balance - self.start_balance if self.start_balance is not None else None
        start = f"{self.start_balance:,}" if self.start_balance is not None else "等待读数"
        u.SetWindowTextW(self.start_field, f"起始金额    {start}")
        u.SetWindowTextW(self.header, f"{status}     本次总盈亏")
        self.profit_color(self.total_field, total)
        u.SetWindowTextW(self.total_field, f"{total:+,}" if total is not None else "—")
        for index, cells in enumerate(self.cells):
            profit = None
            values = ["", "", "", ""]
            if index < len(self.recent):
                number, details, profit = self.recent[-1-index]
                values = [str(number), "—", "—", f"{profit:+,}" if profit is not None else "—"]
                if details:
                    (value, cost), won = details
                    values[1:3] = [f"{value:,}", ("（我）" if won else "") + f"{cost:,}"]
            self.profit_color(cells[-1], profit)
            for hwnd, value in zip(cells, values):
                u.SetWindowTextW(hwnd, value)

    def set_start(self, amount):
        self.start_balance = self.balance = amount
        self.render()

    def record_balance(self, amount, details):
        profit = amount - self.balance if self.balance is not None else None
        if self.start_balance is None:
            self.start_balance = amount
        self.rounds += 1
        self.balance = amount
        self.recent.append((self.rounds, details, profit))
        self.render()

    def update(self, window):
        changed = self.game_active != bool(window)
        if changed:
            self.game_active = bool(window)
            self.render()
        pos = (window[1][0]+45, window[1][1]+330) if window and not self.dragged else self.position or (45, 330)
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
