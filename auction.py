"""绝区零拍卖助手。在拍卖大厅启动，F10 停止。"""
import argparse
import ctypes as ct
from ctypes import wintypes as wt
from pathlib import Path
import time
import logging
import subprocess
from logging.handlers import RotatingFileHandler
import sys

BASE = Path(__file__).resolve().parent
LOG_PATH = BASE / "拍卖运行.log"
log = logging.getLogger("auction")


def start_logging():
    handler = RotatingFileHandler(LOG_PATH, maxBytes=2_000_000, backupCount=2,
                                  encoding="utf-8", delay=False)
    handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    log.setLevel(logging.INFO)
    log.addHandler(handler)
    log.addHandler(logging.StreamHandler())

    def report_error(kind, value, traceback):
        log.error("运行异常，脚本退出", exc_info=(kind, value, traceback))
    sys.excepthook = report_error
    log.info("启动脚本，日志位置 %s", LOG_PATH)


if __name__ == "__main__":
    start_logging()

import numpy as np
from PIL import Image, ImageGrab
from scipy.signal import correlate

POSITIONS = {
    "storage": (673, 498), "storage_next": (1458, 1088),
    "hall": (252, 49), "match": (2269, 1354), "success": (1134, 430),
    "ready": (1473, 1036), "continue": (2150, 1308), "final": (976, 60),
    "bid": (2109, 1308), "next": (1235, 1161),
}
TEMPLATES = {k: np.asarray(Image.open(BASE / "templates" / f"{k}.png"), dtype=np.float32)
             for k in POSITIONS}
POINTS = {"匹配": (2305, 1371), "准备": (1510, 1054), "继续": (2195, 1330),
          "加价": (2256, 1065), "确认出价": (2195, 1330)}
BUTTON_SETTLE = 1.25
CLICK_INTERVAL = 1.4
BID_INTERVAL = 0.4


def find_label(frame, key, wide=False, scores_seen=None):
    x, y = POSITIONS[key]
    template = TEMPLATES[key]
    h, w = template.shape
    box = (200, 960, 2500, 1432) if wide else (x-8, y-8, x+w+8, y+h+8)
    area = np.asarray(frame.crop(box), dtype=np.float32)
    centered = template - template.mean()
    # 逐位置归一化相关系数，同时兼容悬停时文字明暗反转。
    def sums(values):
        integral = np.pad(values, ((1, 0), (1, 0))).cumsum(0, dtype=np.float64).cumsum(1)
        return integral[h:, w:] - integral[:-h, w:] - integral[h:, :-w] + integral[:-h, :-w]
    variance = np.maximum(sums(area * area) - sums(area)**2 / (h*w), 1)
    scores = np.abs(correlate(area, centered, mode="valid", method="fft"))
    scores /= np.sqrt(variance * np.sum(centered**2))
    row, col = np.unravel_index(scores.argmax(), scores.shape)
    if scores_seen is not None:
        scores_seen[key + ("(扩展区域)" if wide else "")] = round(float(scores[row, col]), 3)
    if scores[row, col] >= 0.84:
        return int(box[0]+col+w//2), int(box[1]+row+h//2)


def recognize(frame, second_page=False, scores_seen=None):
    for key, guard in (("match", "hall"), ("ready", "success"), ("bid", "final"),
                       ("continue", None), ("next", None)):
        point = find_label(frame, key, scores_seen=scores_seen)
        if point and (guard is None or find_label(frame, guard, scores_seen=scores_seen)):
            return key, point
    if second_page:
        point = find_label(frame, "next", wide=True, scores_seen=scores_seen)
        if point:
            return "next", point
    return "", None


class Auction:
    def __init__(self):
        self.status = "等待拍卖大厅"
        self.scores = {}
        self.started = False
        self.bid_step = 0
        self.next_count = 0
        self.first_result = None
        self.last_label = ""
        self.visible = ""
        self.visible_since = 0
        self.last_seen = 0
        self.after = 0

    @staticmethod
    def result_panel(frame):
        return np.asarray(frame.crop((540, 355, 2010, 1100)).resize((128, 64)), dtype=np.int16)

    def decide(self, frame, now):
        self.scores.clear()
        key, point = recognize(frame, self.next_count == 1, self.scores)
        if self.next_count == 2 and find_label(frame, "storage", scores_seen=self.scores):
            point = find_label(frame, "storage_next", scores_seen=self.scores)
            key = "storage_next" if point else ""
        if key == "next" and self.next_count == 1:
            panel = self.result_panel(frame)
            if np.mean(abs(panel-self.first_result) > 18) >= 0.035:
                key = "next2"
        if key != self.visible:
            self.visible = key
            self.visible_since = now
        if not key:
            self.status = "未识别页面"
            if now - self.last_seen > 0.8:
                self.last_label = ""
            return
        if now - self.visible_since < BUTTON_SETTLE or now < self.after:
            self.status = f"已识别 {key}，等待按钮稳定"
            return
        repeated = key == self.last_label
        self.last_seen = now
        self.last_label = key
        self.status = f"已识别 {key}，等待页面变化"
        if key == "match":
            if repeated:
                return
            self.started = True
            self.bid_step = self.next_count = 0
            action = "匹配"
        elif not self.started:
            self.status = f"已识别 {key}，脚本尚未从大厅启动"
            return
        elif key == "bid":
            if self.bid_step >= 3:
                self.status = "已尝试确认出价，等待结算"
                return
            if self.bid_step == 2:
                x, y = point
                label = np.asarray(frame.crop((x-84, y-20, x+84, y+20)))
                if np.percentile(label, 95) - np.percentile(label, 5) < 120:
                    self.status = "确认出价按钮灰暗，保留当前报价"
                    return
            action = "加价" if self.bid_step < 2 else "确认出价"
            self.bid_step += 1
        elif key == "storage_next":
            self.next_count = 3
            action = "仓库页下一步"
        elif key in ("next", "next2"):
            if self.next_count >= 2:
                return
            if self.next_count == 0:
                self.first_result = self.result_panel(frame)
            elif key != "next2":
                return
            self.next_count += 1
            action = "下一步"
        else:
            if repeated:
                return
            action = "准备" if key == "ready" else "继续"
        self.after = now + (BID_INTERVAL if action == "加价" else CLICK_INTERVAL)
        return action, POINTS.get(action, point)


user = ct.WinDLL("user32", use_last_error=True)
user.GetForegroundWindow.restype = wt.HWND
user.WindowFromPoint.argtypes = [wt.POINT]
user.WindowFromPoint.restype = wt.HWND
user.GetAncestor.argtypes = [wt.HWND, wt.UINT]
user.GetAncestor.restype = wt.HWND
for name, args in {"GetWindowTextW": [wt.HWND, wt.LPWSTR, ct.c_int],
                   "GetClientRect": [wt.HWND, ct.POINTER(wt.RECT)],
                   "ClientToScreen": [wt.HWND, ct.POINTER(wt.POINT)]}.items():
    getattr(user, name).argtypes = args


def game_window():
    hwnd = user.GetForegroundWindow()
    title = ct.create_unicode_buffer(128)
    user.GetWindowTextW(hwnd, title, len(title))
    if title.value != "绝区零":
        return None, "游戏不在前台或前台窗口标题与绝区零不符"
    rect, origin = wt.RECT(), wt.POINT()
    if user.GetClientRect(hwnd, ct.byref(rect)) and user.ClientToScreen(hwnd, ct.byref(origin)):
        if abs(rect.right-2560) <= 4 and abs(rect.bottom-1440) <= 8:
            return (hwnd, (origin.x, origin.y, origin.x+rect.right, origin.y+rect.bottom)), "已识别前台游戏窗口"
        return None, f"游戏客户区为 {rect.right}×{rect.bottom}，目标为 2560×1440"
    return None, "读取游戏客户区或屏幕坐标失败"


def request_admin():
    log.info("请确认 Windows 管理员授权以启动自动点击模式。")
    launch = ct.windll.shell32.ShellExecuteW
    launch.argtypes = [wt.HWND, wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR, ct.c_int]
    launch.restype = ct.c_void_p
    result = launch(None, "runas", sys.executable,
                    subprocess.list2cmdline([str(Path(__file__).resolve())]), str(BASE), 1)
    if (result or 0) <= 32:
        raise RuntimeError(f"管理员启动未完成（ShellExecuteW={result}），可右键启动拍卖.cmd 选择以管理员身份运行")


def stopped():
    return bool(user.GetAsyncKeyState(0x79) & 0x8001)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preview", action="store_true", help="仅显示拟执行动作")
    args = parser.parse_args()
    if not args.preview and not ct.windll.shell32.IsUserAnAdmin():
        request_admin()
        return
    user.SetProcessDpiAwarenessContext(ct.c_void_p(-4))
    auction = Auction()
    log.info("%s，从拍卖大厅开始，按 F10 停止。", "预览模式" if args.preview else "自动点击模式")
    last_window = last_status = None
    reported = 0.0
    while not stopped():
        window, reason = game_window()
        now = time.monotonic()
        if reason != last_window:
            log.info("%s %s", reason, window or "")
            last_window = reason
            last_status = None
            auction.visible = ""
        if window:
            hwnd, box = window
            frame = ImageGrab.grab(bbox=box, all_screens=True).convert("L")
            decision = auction.decide(frame, time.monotonic())
            if auction.status != last_status or now - reported >= 10:
                log.info("%s；识别分数 %s（阈值 0.84）", auction.status, auction.scores)
                last_status, reported = auction.status, now
            if decision:
                action, (x, y) = decision
                pos = wt.POINT(box[0]+x, box[1]+y)
                if stopped():
                    break
                if game_window()[0] != window or user.GetAncestor(user.WindowFromPoint(pos), 2) != hwnd:
                    log.warning("取消动作 %s：前台窗口、尺寸或点击位置的窗口发生变化，已停止", action)
                    return
                log.info("%s %s，屏幕坐标 (%d, %d)", "预览" if args.preview else "尝试点击", action, pos.x, pos.y)
                if not args.preview:
                    ct.set_last_error(0)
                    if not user.SetCursorPos(pos.x, pos.y):
                        code = ct.get_last_error()
                        raise OSError(f"SetCursorPos 移动鼠标失败，Windows 错误码 {code}，"
                                      f"目标 ({pos.x}, {pos.y})")
                    user.mouse_event(2, 0, 0, 0, 0)
                    try:
                        time.sleep(0.045)
                    finally:
                        user.mouse_event(4, 0, 0, 0, 0)
                    log.info("已发送鼠标按下和释放：%s", action)
        time.sleep(0.16)
    log.info("F10 停止")


if __name__ == "__main__":
    main()
