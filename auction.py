"""绝区零拍卖助手。可从任意拍卖阶段启动，F10 停止。"""
import argparse
import ctypes as ct
from ctypes import wintypes as wt
from pathlib import Path
import time
import logging
import os
import subprocess
from logging.handlers import RotatingFileHandler
import sys

BASE = Path(__file__).resolve().parent
APP_DIR = Path(sys.executable).parent if getattr(sys, "frozen", False) else BASE
LOG_PATH = APP_DIR / "拍卖运行.log"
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
from overlay import ProfitOverlay
from settlement import read_settlement, read_bid_amount, read_balance

POSITIONS = {
    "bid_too_low": (987, 677),
    "room_mismatch": (1046, 678), "room_ok": (1268, 816),
    "balance_coin": (2284, 46), "lost": (1116, 219), "won": (1098, 217),
    "reward": (1240, 542), "reward_ok": (1269, 954),
    "storage": (673, 498), "storage_next": (1458, 1088),
    "full_attempts": (2080, 1212),
    "hall_stats": (1188, 230), "hall": (252, 49), "match": (2269, 1354), "success": (1134, 430),
    "ready": (1473, 1036), "continue": (2150, 1308), "final": (976, 60),
    "bid": (2109, 1308), "next": (1235, 1161),
}
TEMPLATES = {k: np.asarray(Image.open(BASE / "templates" / f"{k}.png"), dtype=np.float32)
             for k in POSITIONS}
POINTS = {"匹配": (2305, 1371), "准备": (1510, 1054), "继续": (2195, 1330),
          "小加价": (1976, 1065), "大加价": (2256, 1065), "确认出价": (2195, 1330)}
BUTTON_SETTLE = 1.25
CLICK_INTERVAL = 1.4
BID_INTERVAL = 0.2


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


def recognize(frame, scores_seen=None):
    for key, guard in (("room_ok", "room_mismatch"), ("reward_ok", "reward"), ("storage_next", "storage"), ("match", "hall"), ("ready", "success"), ("bid", "final"),
                       ("continue", None), ("next", None)):
        point = find_label(frame, key, scores_seen=scores_seen)
        if point and key == "room_ok" and find_label(frame, "bid_too_low", scores_seen=scores_seen):
            return "bid_too_low", point
        if point and key == "match" and find_label(frame, "hall_stats", scores_seen=scores_seen):
            return key, point
        if point and (guard is None or find_label(frame, guard, scores_seen=scores_seen)):
            return key, point
    point = find_label(frame, "next", wide=True, scores_seen=scores_seen)
    if point:
        return "next", point
    return "", None


class Auction:
    def __init__(self):
        self.status = "等待拍卖大厅"
        self.scores = {}
        self.bid_step = 0
        self.over_limit = False
        self.visible = ""
        self.visible_since = 0
        self.counts = (0, 2)
        self.plan = None
        self.limit = None
        self.f9_down = False
        self.after = 0

    def bid_permitted(self, rgb):
        if self.over_limit:
            self.status = "本局报价已超限，跳过出价"
            return False
        price = read_bid_amount(rgb)
        if price is None or self.limit is None:
            self.status = "报价或加价额未读清，等待重读"
            return False
        if price > self.limit:
            self.over_limit = True
            self.status = f"报价 {price:,} 超过本局上限 {self.limit:,}"
            log.info(self.status)
            return False
        return True

    def decide(self, frame, now, rgb=None):
        self.scores.clear()
        key, point = recognize(frame, self.scores)
        if key != self.visible:
            self.visible = key
            self.visible_since = now
        if not key:
            self.status = "等待可操作画面"
            return
        if now - self.visible_since < BUTTON_SETTLE or now < self.after:
            self.status = f"等待 {key} 稳定"
            return
        if key == "bid":
            if not find_label(frame, "full_attempts"):
                self.status = "出价次数已变或不可读，等待结算"
                return
            if self.plan is None:
                small = read_bid_amount(rgb, increment="small")
                large = read_bid_amount(rgb, increment=True)
                if small is None or large is None or small >= large:
                    self.status = "等待识别两档加价额"
                    return
                self.plan = self.counts
                small_count, large_count = self.plan
                self.limit = small_count * small + large_count * large + (3 * small) // 2
                log.info("本局小加价 %d × %d，大加价 %d × %d，出价上限 %d",
                         small, small_count, large, large_count, self.limit)
            small_count, large_count = self.plan
            if self.bid_step < large_count:
                action = "大加价"
            elif self.bid_step < small_count + large_count:
                action = "小加价"
            else:
                action = "确认出价"
                if not self.bid_permitted(rgb):
                    return
                x, y = point
                label = np.asarray(frame.crop((x-84, y-20, x+84, y+20)))
                if np.percentile(label, 95) - np.percentile(label, 5) < 120:
                    self.status = "确认出价按钮灰暗，等待"
                    return
        elif key == "bid_too_low":
            action = "出价过低确定"
        else:
            self.plan = self.limit = None
            self.over_limit = False
            self.bid_step = 0
            action = {"room_ok": "房间异常确定", "reward_ok": "领取确认", "match": "匹配", "ready": "准备", "continue": "继续",
                      "next": "下一步", "storage_next": "仓库页下一步"}[key]
        self.status = f"已识别 {key}"
        return action, POINTS.get(action, point)

    def clicked(self, action, now):
        if action in ("小加价", "大加价"):
            self.bid_step += 1
        self.after = now + (BID_INTERVAL if action in ("小加价", "大加价") else CLICK_INTERVAL)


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


class MouseInput(ct.Structure):
    _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("data", wt.DWORD),
                ("flags", wt.DWORD), ("time", wt.DWORD), ("extra", ct.c_size_t)]


class Input(ct.Structure):
    _fields_ = [("kind", wt.DWORD), ("mouse", MouseInput)]


def send_button(flags):
    event = Input(mouse=MouseInput(flags=flags))
    return user.SendInput(1, ct.byref(event), ct.sizeof(event)) == 1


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


class SettlementTracker:
    def __init__(self):
        self.in_round = False
        self.balance_sample = None
        self.details_sample = None
        self.details = None

        self.panel = None
        self.skip_clicked_at = None
        self.sample_since = 0.0

    def observe(self, gray, rgb, key, stable, overlay, now):
        panel = None
        if key == "next":
            if find_label(gray, "won"):
                panel = "won"
            elif find_label(gray, "lost"):
                panel = "lost"
        if panel != self.panel:
            self.panel = panel
            self.details_sample = None
        if panel:
            self.in_round = True
            if self.skip_clicked_at is None:
                return True
            elapsed = now - self.skip_clicked_at
            if self.details is None and elapsed < 10:
                if elapsed < 0.4:
                    return False
                won = panel == "won"
                details = read_settlement(rgb, won)
                if details != self.details_sample:
                    self.details_sample = details
                    self.sample_since = now
                if details is None or now - self.sample_since < 0.8:
                    return False
                self.details = (details, won)
                log.info("稳定结算页：盲盒价值 %d，获拍者花费 %d", *details)
        elif key == "next" and self.skip_clicked_at is not None and self.details is None:
            return now - self.skip_clicked_at >= 10
        if overlay.start_balance is not None and not (key == "match" and self.in_round):
            self.balance_sample = None
            return True
        coin = find_label(gray, "balance_coin")
        amount = read_balance(gray, coin) if coin else None
        confirmed = stable and amount is not None and self.balance_sample == (key, amount)
        self.balance_sample = (key, amount) if amount is not None else None
        if confirmed:
            if key == "match" and self.in_round:
                overlay.record_balance(amount, self.details)
                self.in_round = False
                self.skip_clicked_at = None
                self.details = self.details_sample = None
            elif overlay.start_balance is None:
                overlay.set_start(amount)
            log.info("右上角货币 %d，起始金额 %d", amount, overlay.start_balance)
        return confirmed or key != "match"

def poll_pause(overlay, auction):
    state = user.GetAsyncKeyState(0x78)
    down = bool(state & 0x8000)
    if not auction.f9_down and (down or state & 1):
        overlay.paused = not overlay.paused
        overlay.render()
        auction.visible = ""
        log.info("已暂停" if overlay.paused else "已继续")
    auction.f9_down = down
    return overlay.paused


def request_admin():
    log.info("请确认 Windows 管理员授权以启动自动点击模式。")
    launch = ct.windll.shell32.ShellExecuteW
    launch.argtypes = [wt.HWND, wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR, ct.c_int]
    launch.restype = ct.c_void_p
    args = sys.argv[1:] if getattr(sys, "frozen", False) else [str(Path(__file__).resolve()), *sys.argv[1:]]
    if getattr(sys, "frozen", False):
        os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    result = launch(None, "runas", sys.executable, subprocess.list2cmdline(args), str(APP_DIR), 1)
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
    overlay = ProfitOverlay()
    tracker = SettlementTracker()
    log.info("%s，可从任意拍卖阶段进入，按 F10 停止。", "预览模式" if args.preview else "自动点击模式")
    last_window = last_status = None
    reported = 0.0
    while not stopped():
        window, reason = game_window()
        overlay.update(window)
        if overlay.exit_requested:
            break
        auction.counts = tuple(overlay.counts)
        now = time.monotonic()
        if reason != last_window:
            log.info("%s %s", reason, window or "")
            last_window = reason
            last_status = None
            auction.visible = ""
        paused = poll_pause(overlay, auction)
        if window and not paused and not user.GetAsyncKeyState(1) & 0x8000:
            hwnd, box = window
            rgb = ImageGrab.grab(bbox=box, all_screens=True)
            frame = rgb.convert("L")
            captured = time.monotonic()
            decision = auction.decide(frame, captured, rgb)
            if not tracker.observe(frame, rgb, auction.visible, captured-auction.visible_since >= BUTTON_SETTLE, overlay, captured):
                decision = None
                auction.status = "等待结算数字稳定" if tracker.panel else "等待确认右上角货币金额"
            if auction.status != last_status or now - reported >= 10:
                log.info("%s；识别分数 %s（阈值 0.84）", auction.status, auction.scores)
                last_status, reported = auction.status, now
            if decision:
                action, (x, y) = decision
                pos = wt.POINT(box[0]+x, box[1]+y)
                if stopped():
                    break
                if poll_pause(overlay, auction):
                    continue
                if game_window()[0] != window or user.GetAncestor(user.WindowFromPoint(pos), 2) != hwnd:
                    log.warning("跳过 %s：窗口已变化，重新识别", action)
                    auction.visible = ""
                    continue
                log.info("%s %s，屏幕坐标 (%d, %d)", "预览" if args.preview else "尝试点击", action, pos.x, pos.y)
                if not args.preview:
                    ct.set_last_error(0)
                    if not user.SetCursorPos(pos.x, pos.y):
                        code = ct.get_last_error()
                        log.warning("移动鼠标失败，错误码 %s，稍后重试", code)
                        auction.after = time.monotonic() + CLICK_INTERVAL
                        continue
                    actual = wt.POINT()
                    if (not user.GetCursorPos(ct.byref(actual)) or
                            abs(actual.x-pos.x) > 4 or abs(actual.y-pos.y) > 4 or
                            game_window()[0] != window):
                        auction.visible = ""
                        continue
                    if action == "确认出价":
                        latest = ImageGrab.grab(bbox=box, all_screens=True)
                        latest_gray = latest.convert("L")
                        if (not find_label(latest_gray, "bid") or not find_label(latest_gray, "final")
                                or not auction.bid_permitted(latest) or game_window()[0] != window):
                            continue
                    if not send_button(2):
                        log.warning("按下鼠标失败，等待重试 %s", action)
                        auction.after = time.monotonic() + CLICK_INTERVAL
                        continue
                    try:
                        time.sleep(0.045)
                    finally:
                        if not send_button(4) and not send_button(4):
                            raise OSError("释放鼠标失败，已停止")
                    landed = wt.POINT()
                    if (user.GetCursorPos(ct.byref(landed)) and
                            max(abs(landed.x-pos.x), abs(landed.y-pos.y)) > 100):
                        log.warning("释放位置偏离按钮，重新识别 %s", action)
                        auction.visible = ""
                        continue
                    log.info("已发送鼠标按下和释放：%s", action)
                    if action == "下一步" and tracker.panel and tracker.skip_clicked_at is None:
                        tracker.skip_clicked_at = time.monotonic()
                        log.info("已点击结算页第一次下一步，开始等待跳过动画后的读数")
                auction.clicked(action, time.monotonic())
        time.sleep(0.03 if auction.visible == "bid" else 0.16)
    overlay.close()
    log.info("脚本已退出")


if __name__ == "__main__":
    main()
