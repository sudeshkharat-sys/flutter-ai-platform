"""
OCR and segmentation steps of the APK tester platform.

Everything here is a Python copy of the Dart code of the app (detector.dart.j2, line_normalizer.dart.j2,
ctc_decoder.dart.j2), step by step, so the laptop gives the same answer as the phone:

  segmentation : mask = coefficients . prototypes, cut to the box, biggest blob, outline, simplified polygon
  OCR engines  : 'crnn' (whole text line + CTC), 'cnn' (one character at a time), 'word' (whole-word model)
                 'mlkit' can NOT run on a laptop (it only exists on the phone)
  text check   : same normalize / exact / contains / similarity rules as the app
"""
import math

import cv2
import numpy as np
from PIL import Image


def dart_round(x):
    """Dart's double.round(): .5 goes away from zero (Python's round() goes to even)."""
    return np.floor(np.asarray(x, dtype=np.float64) + 0.5)


# =====================================================================================
# segmentation (copy of _maskToPolygon, _simplifyPolygon, _dp)
# =====================================================================================
def mask_to_polygon(coeffs, canvas_box, protos, to_image):
    """
    coeffs     : mask coefficients of one detection
    canvas_box : (left, top, right, bottom) 0..1 in the model's input canvas
    protos     : prototype tensor, [1, mh, mw, nm] or [1, nm, mh, mw]
    to_image   : function (u, v) -> (x, y) 0..1 in the original picture
    returns a list of (x, y) points, or None when the mask is empty
    """
    nm = len(coeffs)
    p = protos[0]
    nhwc = p.shape[2] == nm                      # (mh, mw, nm)
    mh, mw = (p.shape[0], p.shape[1]) if nhwc else (p.shape[1], p.shape[2])

    x0 = int(min(max(math.floor(canvas_box[0] * mw), 0), mw - 1))
    x1 = int(min(max(math.ceil(canvas_box[2] * mw), x0 + 1), mw))
    y0 = int(min(max(math.floor(canvas_box[1] * mh), 0), mh - 1))
    y1 = int(min(max(math.ceil(canvas_box[3] * mh), y0 + 1), mh))
    gw, gh = x1 - x0, y1 - y0

    c = np.asarray(coeffs, dtype=np.float64)
    if nhwc:
        logit = p[y0:y1, x0:x1, :].astype(np.float64) @ c
    else:
        logit = np.tensordot(c, p[:, y0:y1, x0:x1].astype(np.float64), axes=(0, 0))
    grid = logit > 0
    if not grid.any():
        return None

    # keep only the largest 4-connected blob
    n, labels, stats, _ = cv2.connectedComponentsWithStats(grid.astype(np.uint8), connectivity=4)
    if n <= 1:
        return None
    best = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    blob = labels == best

    def in_mask(x, y):
        return 0 <= x < gw and 0 <= y < gh and blob[y, x]

    # first blob pixel in scan order
    ys, xs = np.nonzero(blob)
    order = np.lexsort((xs, ys))
    sx, sy = int(xs[order[0]]), int(ys[order[0]])

    # Moore-neighbour boundary trace
    dx = [-1, -1, 0, 1, 1, 1, 0, -1]
    dy = [0, -1, -1, -1, 0, 1, 1, 1]
    contour = [(float(sx), float(sy))]
    cx, cy, direction = sx, sy, 4
    for _ in range(gw * gh * 4):
        moved = False
        for i in range(8):
            d = (direction + 5 + i) % 8
            nx, ny = cx + dx[d], cy + dy[d]
            if in_mask(nx, ny):
                cx, cy, direction, moved = nx, ny, d, True
                break
        if not moved or (cx == sx and cy == sy):
            break
        contour.append((float(cx), float(cy)))
    if len(contour) < 3:
        return None

    simplified = simplify_polygon(contour, 1.0)
    if len(simplified) < 3:
        return None
    return [to_image((x0 + ox + 0.5) / mw, (y0 + oy + 0.5) / mh) for ox, oy in simplified]


def simplify_polygon(pts, eps):
    """Douglas-Peucker on a closed ring (split at the point farthest from the first one)."""
    if len(pts) < 4:
        return pts
    far, best = 0, -1.0
    for i in range(1, len(pts)):
        d = (pts[i][0] - pts[0][0]) ** 2 + (pts[i][1] - pts[0][1]) ** 2
        if d > best:
            best, far = d, i
    a = _dp(pts[:far + 1], eps)
    b = _dp(pts[far:] + [pts[0]], eps)
    return a[:-1] + b[:-1]


def _dp(pts, eps):
    if len(pts) < 3:
        return pts
    a, b = pts[0], pts[-1]
    abx, aby = b[0] - a[0], b[1] - a[1]
    length = math.hypot(abx, aby)
    max_d, idx = 0.0, 0
    for i in range(1, len(pts) - 1):
        apx, apy = pts[i][0] - a[0], pts[i][1] - a[1]
        d = math.hypot(apx, apy) if length == 0 else abs(apx * aby - apy * abx) / length
        if d > max_d:
            max_d, idx = d, i
    if max_d <= eps:
        return [a, b]
    left = _dp(pts[:idx + 1], eps)
    right = _dp(pts[idx:], eps)
    return left[:-1] + right


# =====================================================================================
# picture steps of line_normalizer.dart.j2  (gray uint8 arrays, shape [h, w])
# =====================================================================================
def to_gray(pil_rgb):
    return np.asarray(pil_rgb.convert("L"), dtype=np.uint8)


def equalize_histogram(g):
    hist = np.bincount(g.ravel(), minlength=256)
    total = g.size
    cdf = np.cumsum(hist)
    nonzero = cdf[cdf > 0]
    cdf_min = int(nonzero[0]) if len(nonzero) else 0
    denom = total - cdf_min
    if denom <= 0:
        lut = np.arange(256)
    else:
        lut = np.clip(dart_round((cdf - cdf_min) / denom * 255), 0, 255)
    return lut.astype(np.uint8)[g]


def otsu_threshold(g):
    hist = np.bincount(g.ravel(), minlength=256).astype(np.float64)
    total = g.size
    s = float((np.arange(256) * hist).sum())
    sum_b, w_b, max_var, thr = 0.0, 0.0, -1.0, 127
    for t in range(256):
        w_b += hist[t]
        if w_b == 0:
            continue
        w_f = total - w_b
        if w_f == 0:
            break
        sum_b += t * hist[t]
        m_b, m_f = sum_b / w_b, (s - sum_b) / w_f
        var = w_b * w_f * (m_b - m_f) ** 2
        if var > max_var:
            max_var, thr = var, t
    return thr


def fix_polarity(g):
    """Strokes must be the dark minority: if most pixels are NOT bright, flip the picture."""
    t = otsu_threshold(g)
    bright = int((g > t).sum())
    if bright > g.size // 2:
        return g
    return (255 - g).astype(np.uint8)


def close_dots(g, img_h):
    """Fuse dot-matrix dots into strokes while the crop is still big (only if taller than 2 * img_h)."""
    if g.shape[0] <= img_h * 2:
        return g
    k = max(3, (g.shape[0] // 12) | 1)
    r = k // 2
    yy, xx = np.mgrid[-r:r + 1, -r:r + 1]
    kernel = ((xx * xx + yy * yy) <= r * r).astype(np.uint8)
    inv = 255 - g
    closed = cv2.erode(cv2.dilate(inv, kernel), kernel)
    return (255 - closed).astype(np.uint8)


def resize_and_letterbox(g, img_h, img_w):
    """Height to img_h (keeping the shape), put at the left of a white img_h x img_w canvas."""
    h, w = g.shape
    scale = img_h / h
    nw = int(min(max(dart_round(w * scale), 1), img_w))
    resized = cv2.resize(g, (nw, img_h), interpolation=cv2.INTER_AREA)
    canvas = np.full((img_h, img_w), 255, np.uint8)
    canvas[:, :nw] = resized
    return canvas


def clahe_approx(g, clip=3.0, tiles_x=4, tiles_y=4):
    """Copy of LineNormalizer.claheApprox (tile histograms, clip, bilinear blend of the 4 nearest tiles)."""
    h, w = g.shape
    if w < tiles_x or h < tiles_y:
        return equalize_histogram(g)
    tw, th = math.ceil(w / tiles_x), math.ceil(h / tiles_y)
    luts = np.tile(np.arange(256), (tiles_y, tiles_x, 1)).astype(np.float64)
    for j in range(tiles_y):
        for i in range(tiles_x):
            x0, y0 = i * tw, j * th
            x1, y1 = min(x0 + tw, w), min(y0 + th, h)
            if x1 <= x0 or y1 <= y0:
                continue
            tile = g[y0:y1, x0:x1]
            n = tile.size
            hist = np.bincount(tile.ravel(), minlength=256).astype(np.int64)
            clip_abs = int(min(max(dart_round(clip * n / 256), 1), n))
            excess = int(np.maximum(hist - clip_abs, 0).sum())
            hist = np.minimum(hist, clip_abs) + excess // 256
            cum = np.cumsum(hist)
            luts[j, i] = np.clip(dart_round(cum / n * 255), 0, 255)

    ys, xs = np.arange(h), np.arange(w)
    fy = np.clip((ys - th / 2) / th, 0, tiles_y - 1)
    fx = np.clip((xs - tw / 2) / tw, 0, tiles_x - 1)
    ty0 = np.clip(np.floor(fy).astype(int), 0, tiles_y - 1)
    ty1 = np.clip(ty0 + 1, 0, tiles_y - 1)
    tx0 = np.clip(np.floor(fx).astype(int), 0, tiles_x - 1)
    tx1 = np.clip(tx0 + 1, 0, tiles_x - 1)
    wy = (fy - ty0)[:, None]
    wx = (fx - tx0)[None, :]
    v = g.astype(int)
    a = luts[ty0[:, None], tx0[None, :], v]
    b = luts[ty0[:, None], tx1[None, :], v]
    c = luts[ty1[:, None], tx0[None, :], v]
    d = luts[ty1[:, None], tx1[None, :], v]
    top = a * (1 - wx) + b * wx
    bottom = c * (1 - wx) + d * wx
    return np.clip(dart_round(top * (1 - wy) + bottom * wy), 0, 255).astype(np.uint8)


def color_aware_gray(pil_rgb):
    """Copy of _colorAwareGray: plain gray, but clearly coloured pixels get their chroma stretched to 0..255."""
    a = np.asarray(pil_rgb.convert("RGB")).astype(np.int64)
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    gray = np.clip(dart_round(0.299 * r + 0.587 * g + 0.114 * b), 0, 255).astype(np.int64)
    mx, mn = np.maximum(r, np.maximum(g, b)), np.minimum(r, np.minimum(g, b))
    chroma = mx - mn
    sat = np.where(mx == 0, 0, dart_round(255 * chroma / np.maximum(mx, 1)))
    colored = sat > 60
    out = gray.copy()
    if colored.any():
        c_min, c_max = int(chroma[colored].min()), int(chroma[colored].max())
        rng = float(c_max - c_min)
        if rng > 0:
            out[colored] = np.clip(((chroma[colored] - c_min) / rng * 255.0).astype(np.int64), 0, 255)
    return out.astype(np.uint8)


def normalize_line(pil_rgb, img_h, img_w):
    """CRNN input: gray -> equalize -> polarity -> close dots -> letterbox. Returns float [h, w] 0..1 and the uint8 picture."""
    g = to_gray(pil_rgb)
    g = equalize_histogram(g)
    g = fix_polarity(g)
    g = close_dots(g, img_h)
    out = resize_and_letterbox(g, img_h, img_w)
    return out.astype(np.float32) / 255.0, out


def normalize_for_word(pil_rgb, img_h, img_w, color_aware):
    """Whole-word input: (colour-aware) gray -> CLAHE 8x8 -> polarity -> letterbox."""
    g = color_aware_gray(pil_rgb) if color_aware else to_gray(pil_rgb)
    g = clahe_approx(g, 3.0, 8, 8)
    g = fix_polarity(g)
    out = resize_and_letterbox(g, img_h, img_w)
    return out.astype(np.float32) / 255.0, out


# =====================================================================================
# reading with the models
# =====================================================================================
def _shape(interp):
    return [int(v) for v in interp.get_input_details()[0]["shape"]]


def _run(interp, x):
    inp = interp.get_input_details()[0]
    interp.set_tensor(inp["index"], x.astype(np.float32))
    interp.invoke()
    return interp.get_tensor(interp.get_output_details()[0]["index"])


def ctc_decode(probs, charset, blank_index):
    """Greedy CTC (copy of CtcDecoder.decode): argmax per step, skip repeats and the blank."""
    out, prev = [], -1
    confs = []
    for step in probs:
        idx = int(np.argmax(step))
        if idx != prev and idx != blank_index and 0 <= idx < len(charset):
            out.append(charset[idx])
        if idx != blank_index and 0 <= idx < len(step):
            confs.append(float(step[idx]))
        prev = idx
    return "".join(out), (sum(confs) / len(confs) if confs else None)


def read_crnn(interp, crop, charset, blank_index, log):
    shape = _shape(interp)
    if len(shape) != 4 or shape[3] != 1:
        log.add(f"[OCR][CRNN] input {shape} is not [1, H, W, 1]: cannot read")
        return None
    h, w = shape[1], shape[2]
    x, shown = normalize_line(crop, h, w)
    out = _run(interp, x.reshape(1, h, w, 1))
    if out.ndim != 3:
        log.add(f"[OCR][CRNN] output {list(out.shape)} is not [1, T, C]: cannot read")
        return None
    text, conf = ctc_decode(out[0], charset, blank_index)
    return {"text": text, "conf": conf, "input": Image.fromarray(shown)}


def read_word(interp, crop, labels, color_aware, log):
    shape = _shape(interp)
    if len(shape) != 4 or shape[3] != 1:
        log.add(f"[OCR][WORD] input {shape} is not [1, H, W, 1]: cannot read")
        return None
    h, w = shape[1], shape[2]
    x, shown = normalize_for_word(crop, h, w, color_aware)
    out = _run(interp, x.reshape(1, h, w, 1))[0]
    if len(out) != len(labels):
        log.add(f"[OCR][WORD] output has {len(out)} values but there are {len(labels)} labels: wrong labels file")
        return None
    order = np.argsort(-out)
    best = int(order[0])
    second = int(order[1]) if len(order) > 1 else -1
    return {"label": labels[best], "conf": float(out[best]),
            "second": labels[second] if second >= 0 else "", "second_conf": float(out[second]) if second >= 0 else 0.0,
            "input": Image.fromarray(shown)}


# ---- per-character (CNN) ----
def contained(inner, outer):
    """How much of [inner] lies inside [outer] (0..1). Boxes are (l, t, r, b)."""
    l, t = max(inner[0], outer[0]), max(inner[1], outer[1])
    r, b = min(inner[2], outer[2]), min(inner[3], outer[3])
    iw, ih = max(r - l, 0.0), max(b - t, 0.0)
    area = (inner[2] - inner[0]) * (inner[3] - inner[1])
    return (iw * ih) / area if area > 0 else 0.0


def group_into_rows(boxes):
    """Copy of _groupIntoCharRows. boxes = list of dicts with 'box'. Returns rows, left to right, top to bottom."""
    if not boxes:
        return []
    heights = sorted(b["box"][3] - b["box"][1] for b in boxes)
    mid = len(heights) // 2
    med_h = heights[mid] if len(heights) % 2 else (heights[mid - 1] + heights[mid]) / 2

    def cy(b):
        return b["box"][1] + (b["box"][3] - b["box"][1]) / 2

    def row_cy(row):
        return sum(cy(b) for b in row) / len(row)

    rows = []
    for b in sorted(boxes, key=cy):
        for row in rows:
            if abs(cy(b) - row_cy(row)) < med_h * 0.6:
                row.append(b)
                break
        else:
            rows.append([b])
    for row in rows:
        row.sort(key=lambda b: b["box"][0])
    rows.sort(key=row_cy)
    return rows


def char_boxes_in_region(region, all_dets):
    """Copy of _charBoxesInsideRegion (CNN engine, detector gives the character boxes)."""
    def is_char(d):
        return len(d["cls"].strip()) == 1 or d["cls"].strip().lower() == "char"

    chars = [d for d in all_dets if is_char(d) and contained(d["box"], region["box"]) >= 0.5]
    if not chars:
        chars = [d for d in all_dets if is_char(d)]
    chars = [dict(d, cls="?") if d["cls"].strip().lower() == "char" else d for d in chars]
    return [b for row in group_into_rows(chars) for b in row]


def char_crop_for_cnn(source, box, size, margin=0.12):
    """Copy of _extractCharCropForClassifier -> float [size, size] 0..1, or None."""
    W, H = source.size
    bx, by = int(dart_round(box[0] * W)), int(dart_round(box[1] * H))
    bw, bh = int(dart_round((box[2] - box[0]) * W)), int(dart_round((box[3] - box[1]) * H))
    mx, my = int(dart_round(bw * margin)), int(dart_round(bh * margin))
    x1, y1 = min(max(bx - mx, 0), W - 1), min(max(by - my, 0), H - 1)
    x2, y2 = min(max(bx + bw + mx, 0), W), min(max(by + bh + my, 0), H)
    if x2 - x1 < 2 or y2 - y1 < 2:
        return None
    g = to_gray(source.crop((x1, y1, x2, y2)))
    g = clahe_approx(g, 3.0, 4, 4)
    ch, cw = g.shape
    scale = size / max(ch, cw)
    nw = int(min(max(dart_round(cw * scale), 1), size))
    nh = int(min(max(dart_round(ch * scale), 1), size))
    resized = cv2.resize(g, (nw, nh), interpolation=cv2.INTER_AREA)
    edge = np.concatenate([resized[0, :], resized[0, :], resized[nh - 1, :], resized[:, 0], resized[:, nw - 1]])
    pad = int(np.sort(edge)[len(edge) // 2]) if len(edge) else 255
    canvas = np.full((size, size), pad, np.uint8)
    y0, x0 = (size - nh) // 2, (size - nw) // 2
    canvas[y0:y0 + nh, x0:x0 + nw] = resized
    return canvas.astype(np.float32) / 255.0


def read_cnn_chars(interp, source, char_boxes, charset, log):
    shape = _shape(interp)
    if len(shape) != 4:
        log.add(f"[OCR][CNN] input {shape} is not [1, size, size, 1]: cannot read")
        return None
    size = shape[1]
    if shape[3] != 1:
        log.add(f"[OCR][CNN] WARNING: model wants {shape[3]} channels but crops are single-channel gray")
    text, boxes = [], []
    for b in char_boxes:
        crop = char_crop_for_cnn(source, b["box"], size)
        if crop is None:
            log.add(f"[OCR][CNN] skipped a char box (too small) {b['box']}")
            continue
        probs = _run(interp, crop.reshape(1, size, size, 1))[0]
        best = int(np.argmax(probs))
        ch = charset[best] if 0 <= best < len(charset) else "?"
        text.append(ch)
        boxes.append({"box": b["box"], "char": ch, "conf": float(probs[best])})
    return {"text": "".join(text), "boxes": boxes}


# ---- line crops for the CRNN engine ----
def line_crops_in_region(region, all_dets, source):
    """Copy of _lineCropsInsideRegion: rows of single-letter boxes inside the region, each cut as one line."""
    chars = [d for d in all_dets if len(d["cls"].strip()) == 1 and contained(d["box"], region["box"]) >= 0.5]
    crops = []
    W, H = source.size
    for row in group_into_rows(chars):
        l = min(b["box"][0] for b in row)
        t = min(b["box"][1] for b in row)
        r = max(b["box"][2] for b in row)
        b_ = max(b["box"][3] for b in row)
        x1 = min(max(int(dart_round(l * W)) - 4, 0), W - 1)
        y1 = min(max(int(dart_round(t * H)) - 4, 0), H - 1)
        x2 = min(max(int(dart_round(r * W)) + 4, 1), W)
        y2 = min(max(int(dart_round(b_ * H)) + 4, 1), H)
        if x2 - x1 < 2 or y2 - y1 < 2:
            continue
        crops.append(source.crop((x1, y1, x2, y2)))
    return crops


# =====================================================================================
# text check (copy of the helpers in detector.dart.j2)
# =====================================================================================
def normalize_ocr(s):
    return "".join(c for c in s.upper() if "A" <= c <= "Z" or "0" <= c <= "9")


def split_targets(target):
    import re

    parts = [normalize_ocr(p) for p in re.split(r"[|,]", target)]
    parts = [p for p in parts if p]
    return parts or [normalize_ocr(target)]


def levenshtein(a, b):
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        cur = [i] + [0] * len(b)
        for j in range(1, len(b) + 1):
            cur[j] = prev[j - 1] if a[i - 1] == b[j - 1] else 1 + min(prev[j], cur[j - 1], prev[j - 1])
        prev = cur
    return prev[len(b)]


def ocr_similarity(extracted, target):
    if not target:
        return 1.0
    if not extracted:
        return 0.0
    if extracted == target:
        return 1.0
    best, n = 0.0, len(target)
    for start in range(0, len(extracted) - n + 1):
        best = max(best, 1.0 - levenshtein(extracted[start:start + n], target) / n)
    if len(extracted) < n:
        best = max(best, 1.0 - levenshtein(extracted, target) / n)
    return best


def matches_one(read, target, contains=False):
    if contains:
        if not target:
            return False
        if target in read:
            return True
        if len(target) < 6:
            return False
        for i in range(len(read)):
            for n in (len(target) - 1, len(target), len(target) + 1):
                if i + n > len(read):
                    continue
                if levenshtein(read[i:i + n], target) <= 1:
                    return True
        return False
    if len(target) <= 8:
        return read == target or target in read
    return ocr_similarity(read, target) >= 0.9


def matches_any(read, targets, contains=False):
    return any(matches_one(read, t, contains) for t in targets)
