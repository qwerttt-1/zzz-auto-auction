"""Read the fixed-layout settlement panel at the game's reference resolution."""
from pathlib import Path
import re

import numpy as np
from PIL import Image
from scipy.ndimage import find_objects, label

CHARACTERS = "0123456789+-,"
atlas = Image.open(Path(__file__).parent / "templates/settlement_digits.png")
GLYPHS = np.asarray(atlas, dtype=np.float32).reshape(-1, 28, len(CHARACTERS), 20).transpose(0, 2, 1, 3) / 255


def glyph_errors(piece):
    sample = Image.fromarray(piece.astype("uint8") * 255).resize((20, 28), Image.Resampling.BILINEAR)
    return np.abs(GLYPHS - np.asarray(sample)/255).mean(axis=(2, 3)).min(axis=0)


def read_bid_amount(image, increment=False):
    if image is None:
        return None
    box = (2132, 1017, 2384, 1077) if increment else (1690, 898, 2315, 959)
    if increment == "small":
        box = (1850, 1017, 2102, 1077)
    rgb = np.asarray(image.crop(box).convert("RGB"), dtype=np.int16)
    red, green, blue = rgb.transpose(2, 0, 1)
    mask = rgb.min(axis=2) > 185 if increment else (red > 185) & (green > 120) & (red-blue > 110)
    parts = find_objects(label(mask, np.ones((3, 3)))[0])
    if increment == "small":
        separated = []
        for y, x in parts:
            glyph = mask[y, x]
            h, w = glyph.shape
            if w <= h:
                separated.append((y, x))
                continue
            count = round(w / (0.76*h))
            edges = [0]
            for i in range(1, count):
                center = round(w*i/count)
                cut = center-2 + int(np.argmin(glyph[:, center-2:center+3].sum(axis=0)))
                if glyph[:, cut].sum() > 3:
                    return None
                edges.append(cut)
            for start, end in zip(edges, edges[1:]+[w]):
                separated.append((y, slice(x.start+start, x.start+end)))
        parts = separated
    symbols = []
    for y, x in sorted(parts, key=lambda part: part[1].start):
        if x.start == 0 or x.stop == mask.shape[1] or y.start == 0 or y.stop == mask.shape[0]:
            return None
        errors = glyph_errors(mask[y, x])
        first, second = errors.argsort()[:2]
        if errors[first] > 0.19 or errors[second] - errors[first] < 0.035:
            return None
        symbols.append(CHARACTERS[first])
    text = "".join(symbols)
    pattern = (r"\+" if increment else "") + r"[1-9]\d{0,2}(?:,\d{3})*"
    if re.fullmatch(pattern, text):
        return int(text.replace(",", ""))
    return None


def read_number(image, box, signed=False):
    data = np.asarray(image.crop(box).convert("RGB"), dtype=np.int16)
    if signed:
        difference = data[:, :, 1] - data[:, :, 0]
        peak = np.abs(difference).max()
        if peak < 75:
            return None
        mask = np.abs(difference) > 0.85 * peak
        positive = np.median(difference[mask]) > 0
    else:
        mask = data.mean(axis=2) < 57
    parts = sorted(find_objects(label(mask, np.ones((3, 3)))[0]), key=lambda part: part[1].start)
    symbols = []
    for y, x in parts:
        glyph = mask[y, x]
        h, w = glyph.shape
        if glyph.size < 6:
            continue
        # 邻接的粗体数字在抗锯齿边缘偶尔只有一个像素相连。
        pieces = [glyph]
        if w > 22 and h >= 18:
            count = round(w / (0.76 * h))
            cuts = []
            for idx in range(1, count):
                center = round(idx*w/count)
                cut = center - 2 + np.argmin(glyph[:,center-2:center+3].sum(0))
                cuts.append(cut)
            pieces = np.split(glyph, cuts, axis=1)
        for piece in pieces:
            if not piece.any():
                return None
            rows, cols = np.where(piece)
            piece = piece[rows.min():rows.max()+1, cols.min():cols.max()+1]
            ph, pw = piece.shape
            errors = glyph_errors(piece)
            if ph < 13:
                allowed = "-" if pw > ph else ","
            elif signed and not symbols:
                allowed = "+"
            else:
                allowed = CHARACTERS[:10]
            best = min(allowed, key=lambda ch: errors[CHARACTERS.index(ch)])
            if errors[CHARACTERS.index(best)] > 0.24:
                return None
            symbols.append(best)
    text = "".join(symbols)
    pattern = (r"[+-]" if signed else "") + r"(?:\d{1,3}(?:,\d{3})+|\d+)"
    if not re.fullmatch(pattern, text) or (signed and text.startswith("+") != positive):
        return None
    return int(text.replace(",", ""))


def read_settlement(image, won):
    badge = np.asarray(image.crop((603, 978, 635, 1001)).convert("RGB"), dtype=np.int16)
    red_badge = np.mean((badge[:,:,0] - badge[:,:,1] > 100) & (badge[:,:,0] > 160)) > 0.5
    if red_badge == won:
        return None
    value = read_number(image, (575, 647, 805, 685))
    cost = read_number(image, (863, 647, 1093, 685))
    if value is not None and cost is not None:
        winner_profit = read_number(image, (695, 777, 970, 818), signed=True)
        if winner_profit == value - cost:
            return value, cost


BALANCE_DIGITS = np.asarray(Image.open(Path(__file__).parent / "templates/balance_digits.png"))
BALANCE_MASKS = np.stack(np.hsplit(BALANCE_DIGITS > 140, 10))


def read_balance(gray, coin):
    # 八个等宽数字与货币图标相对固定，前导零使用灰色。
    left, top = coin[0] - 205, coin[1] - 10
    digits = []
    for i in range(8):
        x = left + round(i * 19.2)
        patch = np.asarray(gray.crop((x, top, x + 19, top + 25)))
        peak = np.percentile(patch, 90)
        if peak < 55:
            return None
        mask = patch > max(40, peak * 0.55)
        errors = np.mean(mask != BALANCE_MASKS, axis=(1, 2))
        best, second = errors.argsort()[:2]
        if errors[best] > 0.16 or errors[second] - errors[best] < 0.035:
            return None
        digits.append(str(best))
    return int("".join(digits))
