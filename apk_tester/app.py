"""
APK tester platform -- run the SAME steps as the phone app on a photo, on your laptop, with full logs.

    python app.py        then open  http://localhost:5055

What it does with an uploaded photo (same order as the app):
  1. turns the photo the right way up (EXIF)
  2. light filter of the task (optional): shrink to 1024 px, filter, JPEG q92   -> this is what the detector gets
  3. detector (.tflite): stretch to the model size, RGB 0..1, decode boxes, NMS (0.45 same class, 0.85 other class)
  4. classifier (.tflite): best box of each "classified" class -> cut out with the crop margin from the
     ORIGINAL photo (not the filtered one, same as the app) -> shorter side to model size, centre crop, RGB 0..1
  5. result: label, percentage, pass / fail by the minimum confidence

Extra for finding problems: probability of EVERY label, the crop the classifier saw, a table of crop
margins (and original vs filtered source), and an optional comparison with the classifier .pt.

Small differences to the phone are possible (Python resize is not byte for byte the Dart one, the
filters are the lighting_test.py versions). Boxes and percentages should be very close.
"""
import base64
import io
import json
import os
import re
import shutil
import sys
import time
import zipfile

import numpy as np
from flask import Flask, jsonify, request, send_file
from PIL import Image, ImageDraw, ImageOps

import ocr_seg as OS

HERE = os.path.dirname(os.path.abspath(__file__))
SETTINGS_FILE = os.path.join(HERE, "settings.json")
BUILDS_DIR = os.path.join(HERE, "builds")

# ---------- light filters (same python code as lighting_test) ----------
FILTERS = {}
try:
    # in the repo it is ../lighting_test, inside a Tester Pack it is ./lighting_test
    sys.path.insert(0, os.path.join(HERE, "..", "lighting_test"))
    sys.path.insert(0, os.path.join(HERE, "lighting_test"))
    from lighting_test import MAKERS  # needs opencv-python

    FILTERS = {k: v for k, v in MAKERS.items() if k != "original"}
except Exception as e:  # filters are optional
    print("Light filters not available:", e)

DEFAULTS = {
    "detector_tflite": "",
    "detector_labels": "",
    "classifier_tflite": "",
    "classifier_labels": "",
    "classifier_pt": "",
    "light_filter": "none",
    "detector_threshold": 0.5,
    "classifier_min_conf": 0.5,
    "crop_margin": 0.12,
    "classified_classes": "CAP",
    "pass_label": "",
    "mandatory_classes": "",
    "ignored_classes": "",
    # OCR (filled from the build; 'letterbox' auto = on when the build has OCR models, like the app)
    "letterbox": "auto",
    "ocr_recognizer_tflite": "",
    "ocr_charset": "",
    "ocr_meta": "",
    "word_tflite": "",
    "word_labels": "",
    "word_meta": "",
    "charonly_tflite": "",
    "charonly_labels": "",
    "ocr_config": "",      # JSON: {"CLASS": {"engine": "crnn|cnn|word|mlkit", "target": "TEXT", "match": "exact|contains"}}
}


# ---------- small helpers ----------
def load_settings():
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            return {**DEFAULTS, **json.load(f)}
    except Exception:
        return dict(DEFAULTS)


def save_settings(s):
    with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
        json.dump(s, f, indent=2)


def split_names(text):
    return [t.strip() for t in str(text or "").replace("\n", ",").split(",") if t.strip()]


def to_b64(pil_img, quality=88):
    buf = io.BytesIO()
    pil_img.save(buf, "JPEG", quality=quality)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


class Log:
    """Lines like the app's debug log."""

    def __init__(self):
        self.lines = []

    def add(self, text):
        self.lines.append(time.strftime("%H:%M:%S") + " | " + text)


# ---------- models ----------
_cache = {}


def load_interpreter(path):
    key = (path, os.path.getmtime(path))
    if key in _cache:
        return _cache[key]
    try:
        from ai_edge_litert.interpreter import Interpreter
    except ImportError:
        try:
            from tflite_runtime.interpreter import Interpreter
        except ImportError:
            import tensorflow as tf

            Interpreter = tf.lite.Interpreter
    it = Interpreter(model_path=path)
    it.allocate_tensors()
    _cache[key] = it
    return it


def read_labels(model_path, labels_path):
    """labels.txt given, or labels_N.txt next to model_N.tflite (that is how the app folder looks)."""
    candidates = []
    if labels_path:
        candidates.append(labels_path)
    base = os.path.basename(model_path)
    if base.startswith("model_"):
        candidates.append(os.path.join(os.path.dirname(model_path), "labels_" + base[len("model_"):].replace(".tflite", ".txt")))
    for c in candidates:
        if c and os.path.exists(c):
            with open(c, encoding="utf-8") as f:
                return [l.strip() for l in f.read().splitlines() if l.strip()], c
    return [], ""


# ---------- detector (same decode as ModelManager._parseGenericYolo, boxes only) ----------
def iou(a, b):
    """a, b = (left, top, right, bottom)"""
    il, it_, ir, ib = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    if ir <= il or ib <= it_:
        return 0.0
    inter = (ir - il) * (ib - it_)
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def nms(dets, iou_threshold=0.45):
    ordered = sorted(dets, key=lambda d: -d["conf"])
    kept, gone = [], [False] * len(ordered)
    for i, d in enumerate(ordered):
        if gone[i]:
            continue
        kept.append(d)
        for j in range(i + 1, len(ordered)):
            if gone[j]:
                continue
            v = iou(d["box"], ordered[j]["box"])
            same = d["cls"] == ordered[j]["cls"]
            if (same and v > iou_threshold) or (not same and v > 0.85):
                gone[j] = True
    return kept


def run_detector(interp, photo, labels, threshold, log, letterbox=False):
    """Same as the app: stretch (or letterbox for OCR apps) to the model size, RGB 0..1, decode, NMS.
    A segmentation model also gets its outline polygons (key 'polygon')."""
    inp = interp.get_input_details()[0]
    size = int(inp["shape"][1])
    pad_x = pad_y = 0
    unpad_w = unpad_h = 0
    if letterbox:
        W, H = photo.size
        ratio = min(size / W, size / H)
        unpad_w = int(min(max(OS.dart_round(W * ratio), 1), size))
        unpad_h = int(min(max(OS.dart_round(H * ratio), 1), size))
        pad_x, pad_y = (size - unpad_w) // 2, (size - unpad_h) // 2
        canvas = Image.new("RGB", (size, size), (114, 114, 114))
        canvas.paste(photo.resize((unpad_w, unpad_h), Image.BILINEAR), (pad_x, pad_y))
        stretched = canvas
    else:
        stretched = photo.resize((size, size), Image.BILINEAR)
    x = (np.asarray(stretched, dtype=np.float32) / 255.0)[None, ...]
    interp.set_tensor(inp["index"], x)
    interp.invoke()

    raw = protos = None
    for o in interp.get_output_details():
        rank = len(o["shape"])
        if rank == 3 and raw is None:
            raw = interp.get_tensor(o["index"])[0]
        elif rank == 4 and protos is None:
            protos = interp.get_tensor(o["index"])
    if raw is None:
        log.add("Detector: no [1, a, b] output found")
        return []
    a, b = raw.shape
    if b == 6 and a > 6 and len(labels) != 2:
        log.add("Detector: this looks like an end-to-end export ([1, N, 6]); not supported by this tester")
        return []
    pred = raw if a < b else raw.T           # -> [4 + N, boxes]
    n_cls = min(len(labels), pred.shape[0] - 4)
    n_mask = pred.shape[0] - 4 - len(labels)
    scores = pred[4:4 + n_cls]
    class_id = scores.argmax(axis=0)
    conf = scores.max(axis=0)
    sample = min(pred.shape[1], 200)
    max_coord = float(max(pred[0, :sample].max(), pred[1, :sample].max()))
    coord_scale = float(size) if max_coord > 1.5 else 1.0
    log.add(f"Detector: input {size}x{size} ({'letterbox' if letterbox else 'stretch'}), output {list(raw.shape)}, "
            f"coords {'pixels' if coord_scale > 1 else '0..1'}" + (f", segmentation ({n_mask} mask values)" if protos is not None and n_mask > 0 else ""))

    dets = []
    for i in np.where(conf >= threshold)[0]:
        cx, cy, w, h = (float(pred[k, i]) for k in range(4))
        if letterbox:
            tc = 1.0 if max_coord > 1.5 else float(size)
            ccx, ccy, cw, ch = cx * tc, cy * tc, w * tc, h * tc
            left, top = (ccx - cw / 2 - pad_x) / unpad_w, (ccy - ch / 2 - pad_y) / unpad_h
            right, bottom = left + cw / unpad_w, top + ch / unpad_h
        else:
            left, top = (cx - w / 2) / coord_scale, (cy - h / 2) / coord_scale
            right, bottom = left + w / coord_scale, top + h / coord_scale
        det = {
            "cls": labels[class_id[i]] if class_id[i] < len(labels) else f"unknown (id:{class_id[i]})",
            "conf": float(conf[i]),
            "box": (left, top, right, bottom),
        }
        if protos is not None and n_mask > 0:
            denom = float(size) if max_coord > 1.5 else 1.0
            det["_coeffs"] = [float(v) for v in pred[4 + len(labels):, i]]
            det["_cbox"] = ((cx - w / 2) / denom, (cy - h / 2) / denom, (cx + w / 2) / denom, (cy + h / 2) / denom)
        dets.append(det)
    kept = nms(dets, 0.45)

    if protos is not None and n_mask > 0:
        def to_image(u, v):
            if letterbox:
                return ((u * size - pad_x) / unpad_w, (v * size - pad_y) / unpad_h)
            return (u, v)

        for d in kept:
            d["polygon"] = OS.mask_to_polygon(d.pop("_coeffs"), d.pop("_cbox"), protos, to_image)
        log.add(f"Segmentation: {sum(1 for d in kept if d.get('polygon'))} of {len(kept)} outlines made")
    return kept


# ---------- classifier (same steps as ModelManager._cropForClassifier / _classifyCrop) ----------
def crop_for_classifier(det, source, margin):
    W, H = source.size
    l, t, r, b = det["box"]
    bw, bh = (r - l) * W, (b - t) * H
    x1 = min(max(round(l * W - bw * margin), 0), W - 1)
    y1 = min(max(round(t * H - bh * margin), 0), H - 1)
    x2 = min(max(round(r * W + bw * margin), x1 + 1), W)
    y2 = min(max(round(b * H + bh * margin), y1 + 1), H)
    return source.crop((x1, y1, x2, y2))


def classify_crop(interp, crop):
    inp = interp.get_input_details()[0]
    size = int(inp["shape"][1])
    w, h = crop.size
    scale = size / min(w, h)
    rw, rh = max(size, round(w * scale)), max(size, round(h * scale))
    resized = crop.resize((rw, rh), Image.BILINEAR)
    left, top = (rw - size) // 2, (rh - size) // 2
    resized = resized.crop((left, top, left + size, top + size))
    x = (np.asarray(resized, dtype=np.float32) / 255.0)[None, ...]
    interp.set_tensor(inp["index"], x)
    interp.invoke()
    out = interp.get_tensor(interp.get_output_details()[0]["index"])[0].astype(np.float64)
    if (out < 0).any() or abs(out.sum() - 1.0) > 0.05:      # same rule as the app: softmax only if needed
        e = np.exp(out - out.max())
        out = e / e.sum()
    return out


def classify_with_pt(pt_path, crop, size):
    """The original .pt, for comparison (optional, needs ultralytics)."""
    from ultralytics import YOLO

    model = YOLO(pt_path)
    names = [model.names[k] for k in sorted(model.names.keys())]
    r = model.predict(crop, imgsz=size, verbose=False)[0]
    return names, r.probs.data.cpu().numpy()


# ---------- drawing ----------
def draw_boxes(photo, dets, ignored, mandatory):
    im = photo.copy().convert("RGBA")
    over = Image.new("RGBA", im.size, (0, 0, 0, 0))
    od = ImageDraw.Draw(over)
    lw = max(2, im.width // 250)
    for det in dets:
        color = (0, 200, 0) if det["cls"] in mandatory else ((150, 150, 150) if det["cls"] in ignored else (220, 30, 30))
        if det.get("polygon"):
            pts = [(px * im.width, py * im.height) for px, py in det["polygon"]]
            od.polygon(pts, fill=color + (70,), outline=color + (255,))
    im = Image.alpha_composite(im, over).convert("RGB")
    d = ImageDraw.Draw(im)
    for det in dets:
        color = (0, 200, 0) if det["cls"] in mandatory else ((150, 150, 150) if det["cls"] in ignored else (220, 30, 30))
        l, t, r, b = det["box"]
        box = (l * im.width, t * im.height, r * im.width, b * im.height)
        d.rectangle(box, outline=color, width=lw)
        text = f"{det['cls']} {det['conf'] * 100:.0f}%"
        tw = d.textlength(text)
        d.rectangle((box[0], box[1] - 14, box[0] + tw + 4, box[1]), fill=color)
        d.text((box[0] + 2, box[1] - 13), text, fill=(255, 255, 255))
        for cb in (det.get("ocr") or {}).get("chars", []):
            l, t, r, b = cb["box"]
            cbx = (l * im.width, t * im.height, r * im.width, b * im.height)
            d.rectangle(cbx, outline=(0, 200, 255), width=max(1, lw - 1))
            d.text((cbx[0] + 1, cbx[1] - 11), f"{cb['char']}", fill=(0, 200, 255))
    return im


# ---------- OCR (engines of the app; ML Kit cannot run on a laptop) ----------
def read_lines(path):
    with open(path, encoding="utf-8") as f:
        return [l.strip() for l in f.read().splitlines() if l.strip()]


def load_recognizer(s):
    """CRNN (whole line) or CNN (one character at a time) recognizer, like ModelManager.loadOcrModel."""
    p = s["ocr_recognizer_tflite"]
    if not p or not os.path.exists(p):
        return None
    interp = load_interpreter(p)
    kind = "crnn" if len(interp.get_output_details()[0]["shape"]) == 3 else "cnn"
    charset = read_lines(s["ocr_charset"]) if s["ocr_charset"] and os.path.exists(s["ocr_charset"]) else []
    blank = len(charset)
    if s["ocr_meta"] and os.path.exists(s["ocr_meta"]):
        with open(s["ocr_meta"], encoding="utf-8") as f:
            meta = json.load(f)
        if isinstance(meta.get("charset"), list):
            charset = [str(c) for c in meta["charset"]]
        if isinstance(meta.get("blank_index"), int):
            blank = meta["blank_index"]
    return {"interp": interp, "kind": kind, "charset": charset, "blank": blank}


def load_word(s):
    p = s["word_tflite"]
    if not p or not os.path.exists(p):
        return None
    labels = read_lines(s["word_labels"]) if s["word_labels"] and os.path.exists(s["word_labels"]) else []
    color_aware = True        # older models: colour-boosted gray; "plain_gray": true in the meta = plain gray
    if s["word_meta"] and os.path.exists(s["word_meta"]):
        with open(s["word_meta"], encoding="utf-8") as f:
            color_aware = json.load(f).get("plain_gray") is not True
    return {"interp": load_interpreter(p), "labels": labels, "color_aware": color_aware}


def charonly_boxes_in_region(region, charonly_dets):
    """Copy of _charBoxesInsideRegionAgnostic: 'char' boxes of the separate char-only detector."""
    chars = [d for d in charonly_dets if d["cls"].strip().lower() == "char" and OS.contained(d["box"], region["box"]) >= 0.5]
    if not chars:
        chars = [d for d in charonly_dets if d["cls"].strip().lower() == "char"]
    return [dict(b, cls="?") for row in OS.group_into_rows(chars) for b in row]


def run_ocr(det, dets, original, M, cfg, log):
    """OCR of one detected region, same order of steps as ModelManager._runOcrOnBbox."""
    engine = cfg.get("engine") or "mlkit"
    target = str(cfg.get("target") or "")
    contains = cfg.get("match") == "contains"
    if engine not in ("crnn", "word") and not target:
        return None
    W, H = original.size
    l, t, r, b = det["box"]
    x = int(min(max(OS.dart_round(l * W), 0), W - 1))
    y = int(min(max(OS.dart_round(t * H), 0), H - 1))
    w = int(min(max(OS.dart_round((r - l) * W), 1), W - x))
    h = int(min(max(OS.dart_round((b - t) * H), 1), H - y))
    crop = original.crop((x, y, x + w, y + h))
    res = {"engine": engine, "target": target, "text": "", "match": None, "detail": "", "chars": [], "input": None}

    if engine == "word":
        word = M["word"]
        if word is None:
            res["detail"] = "WORD MODEL NOT LOADED (no whole-word model in the build / settings)"
            return res
        out = OS.read_word(word["interp"], crop, word["labels"], word["color_aware"], log)
        if out is None:
            res["detail"] = "WORD READ FAILED (shape mismatch, see log)"
            return res
        res["text"] = out["label"]
        res["detail"] = (f"{out['label']} {out['conf'] * 100:.0f}% vs {out['second']} {out['second_conf'] * 100:.0f}% "
                         f"[crop {w}x{h}, {'colour' if word['color_aware'] else 'plain'} gray]")
        res["input"] = to_b64(out["input"].convert("RGB"))
        log.add(f"[OCR][WORD] class={det['cls']} read={out['label']} conf={out['conf']:.3f} target={target!r}")
    elif engine == "crnn":
        rec = M["rec"]
        if rec is None:
            res["detail"] = "No OCR recognizer model in the build / settings"
            return res
        if rec["kind"] == "cnn":
            if M["charonly"] is not None:
                boxes = charonly_boxes_in_region(det, M["charonly_dets"])
            else:
                boxes = OS.char_boxes_in_region(det, dets)
            out = OS.read_cnn_chars(rec["interp"], original, boxes, rec["charset"], log)
            res["text"] = out["text"] if out else ""
            res["chars"] = out["boxes"] if out else []
            res["detail"] = f"CNN: {len(boxes)} char box(es) in this region, read '{res['text']}'"
            log.add(f"[OCR][CNN] region={det['cls']} chars={len(boxes)} read={res['text']!r}")
        else:
            crops = OS.line_crops_in_region(det, dets, original)
            reads, shown = [], None
            for c in crops:
                out = OS.read_crnn(rec["interp"], c, rec["charset"], rec["blank"], log)
                if out:
                    shown = shown or out["input"]
                    if out["text"]:
                        reads.append(out["text"])
            if reads:
                res["text"] = " ".join(reads)
            else:
                out = OS.read_crnn(rec["interp"], crop, rec["charset"], rec["blank"], log)
                if out:
                    shown = out["input"]
                    res["text"] = out["text"]
            res["detail"] = f"CRNN: source={'char_boxes(%d line(s))' % len(crops) if crops else 'region crop'}"
            if shown is not None:
                res["input"] = to_b64(shown.convert("RGB"))
            log.add(f"[OCR][CRNN] region={det['cls']} {res['detail']} read={res['text']!r}")
    else:
        res["detail"] = f"engine '{engine}' (Google ML Kit) only exists on the phone, it cannot run on a laptop"
        log.add(f"[OCR] {det['cls']}: {res['detail']}")
        return res

    if target:
        res["match"] = OS.matches_any(OS.normalize_ocr(res["text"]), OS.split_targets(target), contains)
        log.add(f"[OCR] read={res['text']!r} target={target!r} mode={'contains' if contains else 'exact'} matched={res['match']}")
    return res


# ---------- the whole run ----------
def analyse_variant(name, det_photo, original, filtered, s, M, log):
    """One run of detector (+ classifier, OCR) on [det_photo]. Classifier and OCR crops come from [original]."""
    det_interp, det_labels, cls_interp, cls_labels = M["det"], M["det_labels"], M["cls"], M["cls_labels"]
    log.add(f"--- {name} ---")
    dets = run_detector(det_interp, det_photo, det_labels, s["detector_threshold"], log, M["letterbox"])
    dets.sort(key=lambda d: -d["conf"])
    log.add(f"Detections: {len(dets)}")
    for d in dets:
        log.add(f"  {d['cls']} {d['conf'] * 100:.1f}%")

    classified = split_names(s["classified_classes"])
    best = {}
    for d in dets:
        if d["cls"] in classified and (d["cls"] not in best or d["conf"] > best[d["cls"]]["conf"]):
            best[d["cls"]] = d

    panels = []
    if cls_interp is not None:
        size = int(cls_interp.get_input_details()[0]["shape"][1])
        for cname, d in best.items():
            crop = crop_for_classifier(d, original, s["crop_margin"])
            probs = classify_crop(cls_interp, crop)
            order = list(np.argsort(-probs))
            top = int(order[0])
            label = cls_labels[top] if top < len(cls_labels) else f"id {top}"
            confident = probs[top] >= s["classifier_min_conf"]
            passed = (label == s["pass_label"]) if confident else None
            d["classifier"] = {"label": label if confident else "uncertain", "conf": float(probs[top]), "pass": passed}
            log.add(f"  [{cname}] classifier={label} {float(probs[top])!r} (min {s['classifier_min_conf']}) "
                    f"pass={passed}   crop {crop.size[0]}x{crop.size[1]} -> model {size}x{size}")
            panel = {
                "class": cname,
                "crop": to_b64(crop),
                "crop_size": list(crop.size),
                "probs": [{"label": cls_labels[i] if i < len(cls_labels) else f"id {i}", "p": float(probs[i])} for i in order],
                "label": d["classifier"]["label"],
                "conf": float(probs[top]),
                "pass": passed,
                "sweep": [],
                "pt": None,
            }
            # table: what would the classifier say with other margins / from the filtered picture
            sources = [("original", original)] + ([("filtered", filtered)] if filtered is not None else [])
            for margin in (0.0, 0.05, 0.12, 0.2, 0.3, 0.4):
                row = {"margin": margin}
                for sname, simg in sources:
                    p = classify_crop(cls_interp, crop_for_classifier(d, simg, margin))
                    k = int(p.argmax())
                    row[sname] = f"{cls_labels[k] if k < len(cls_labels) else k} {p[k] * 100:.1f}%"
                panel["sweep"].append(row)
            if s["classifier_pt"] and os.path.exists(s["classifier_pt"]):
                try:
                    names, p = classify_with_pt(s["classifier_pt"], crop, size)
                    k = int(np.argmax(p))
                    panel["pt"] = {"best": f"{names[k]} {p[k] * 100:.1f}%",
                                   "all": [{"label": n, "p": float(v)} for n, v in zip(names, p)]}
                    log.add(f"  [{cname}] .pt says {names[k]} {p[k] * 100:.1f}% on the same crop")
                except Exception as e:
                    panel["pt"] = {"error": str(e)}
                    log.add(f"  .pt comparison failed: {e}")
            panels.append(panel)

    # OCR of every class that has OCR switched on
    ocr_fail = []
    if M["ocr_cfg"]:
        if M["charonly"] is not None:
            ci, cl = M["charonly"]
            M["charonly_dets"] = run_detector(ci, det_photo, cl, s["detector_threshold"], log, M["letterbox"])
        for d in dets:
            cfg = M["ocr_cfg"].get(d["cls"])
            if cfg:
                res = run_ocr(d, dets, original, M, cfg, log)
                if res is not None:
                    d["ocr"] = res
                    if res["match"] is False:
                        ocr_fail.append(d["cls"])

    mandatory, ignored = split_names(s["mandatory_classes"]), split_names(s["ignored_classes"])
    found = {d["cls"] for d in dets}
    missing = [c for c in mandatory if c not in found]
    fail_found = [d["cls"] for d in dets if mandatory and d["cls"] not in mandatory and d["cls"] not in ignored]
    cls_fail = [p["class"] for p in panels if p["pass"] is not True]
    ok = not missing and not fail_found and not cls_fail and not ocr_fail
    log.add(f"Result: {'OK' if ok else 'NOT OK'}   missing mandatory: {missing}   fail classes found: {sorted(set(fail_found))}"
            f"   classifier not passing: {cls_fail}   OCR not matching: {ocr_fail}")
    return {
        "name": name,
        "image": to_b64(draw_boxes(det_photo, dets, ignored, mandatory)),
        "detections": [{"cls": d["cls"], "conf": d["conf"], "classifier": d.get("classifier"),
                        "polygon": bool(d.get("polygon")),
                        "ocr": ({k: v for k, v in d["ocr"].items() if k != "chars"} | {"chars": [
                            {"char": c["char"], "conf": c["conf"]} for c in d["ocr"]["chars"]]}) if d.get("ocr") else None}
                       for d in dets],
        "panels": panels,
        "ok": ok,
    }


def analyse(photo_bytes, s):
    log = Log()
    if not s["detector_tflite"] or not os.path.exists(s["detector_tflite"]):
        raise ValueError("Detector .tflite path is empty or does not exist")
    original = ImageOps.exif_transpose(Image.open(io.BytesIO(photo_bytes))).convert("RGB")
    log.add(f"Photo {original.width}x{original.height}")

    det_labels, det_lpath = read_labels(s["detector_tflite"], s["detector_labels"])
    log.add(f"Detector labels ({det_lpath or 'NONE FOUND'}): {det_labels}")
    if not det_labels:
        raise ValueError("No detector labels: give the labels .txt path (one name per line)")
    M = {"det": load_interpreter(s["detector_tflite"]), "det_labels": det_labels,
         "cls": None, "cls_labels": [], "rec": None, "word": None, "charonly": None, "charonly_dets": []}

    if s["classifier_tflite"]:
        if not os.path.exists(s["classifier_tflite"]):
            raise ValueError("Classifier .tflite path does not exist")
        M["cls_labels"], cl_path = read_labels(s["classifier_tflite"], s["classifier_labels"])
        log.add(f"Classifier labels ({cl_path or 'NONE FOUND'}): {M['cls_labels']}")
        M["cls"] = load_interpreter(s["classifier_tflite"])
        log.add(f"Classifier input {M['cls'].get_input_details()[0]['shape'].tolist()}, "
                f"output {M['cls'].get_output_details()[0]['shape'].tolist()}")

    # OCR models and per-class OCR settings
    try:
        M["ocr_cfg"] = json.loads(s["ocr_config"]) if s["ocr_config"].strip() else {}
    except ValueError as e:
        raise ValueError(f"OCR config is not valid JSON: {e}")
    M["rec"] = load_recognizer(s)
    M["word"] = load_word(s)
    if s["charonly_tflite"] and os.path.exists(s["charonly_tflite"]):
        cl, _ = read_labels(s["charonly_tflite"], s["charonly_labels"])
        M["charonly"] = (load_interpreter(s["charonly_tflite"]), cl or ["char"])
    if M["rec"]:
        log.add(f"OCR recognizer: {M['rec']['kind'].upper()}, {len(M['rec']['charset'])} characters, blank index {M['rec']['blank']}")
    if M["word"]:
        log.add(f"Whole-word model: {len(M['word']['labels'])} words {M['word']['labels']}, "
                f"{'colour' if M['word']['color_aware'] else 'plain'} gray")
    if M["charonly"]:
        log.add("Char-only detector loaded")
    M["letterbox"] = {"yes": True, "no": False}.get(s["letterbox"], bool(M["rec"] or M["word"]))
    log.add(f"Settings: filter={s['light_filter']} detector>={s['detector_threshold']} "
            f"classifier>={s['classifier_min_conf']} margin={s['crop_margin']} pass label={s['pass_label'] or '-'} "
            f"letterbox={M['letterbox']}")

    variants = []
    # BEFORE: no filter (full photo straight to the detector)
    variants.append(analyse_variant("BEFORE (no filter)", original, original, None, s, M, log))
    # AFTER: the task's light filter, exactly like the app (shrink to 1024, filter, JPEG q92)
    if s["light_filter"] != "none":
        if s["light_filter"] not in FILTERS:
            raise ValueError(f"Light filter '{s['light_filter']}' not available (is opencv-python installed?)")
        small = original
        if max(original.size) > 1024:
            k = 1024 / max(original.size)
            small = original.resize((round(original.width * k), round(original.height * k)), Image.BILINEAR)
        bgr = np.asarray(small)[:, :, ::-1].copy()
        fixed = FILTERS[s["light_filter"]](bgr)
        if fixed.ndim == 2:
            fixed = np.stack([fixed] * 3, axis=2)
        filtered = Image.fromarray(fixed[:, :, ::-1])
        buf = io.BytesIO()
        filtered.save(buf, "JPEG", quality=92)
        filtered = Image.open(io.BytesIO(buf.getvalue())).convert("RGB")
        variants.append(analyse_variant(f"AFTER ({s['light_filter']})", filtered, original, filtered, s, M, log))
    return {"variants": variants, "log": log.lines}


# ---------- load a build (.apk, exported project .zip, or the exported folder) ----------
def _wanted(path):
    """-> where to store this file inside builds/<name>/, or None if the tester does not need it."""
    p = path.replace("\\", "/")
    base = p.rsplit("/", 1)[-1]
    if "assets/models/" in p and base.lower().endswith((".tflite", ".txt", ".json")):
        return "models/" + base
    if p.endswith("assets/models_manifest.json"):
        return "models_manifest.json"
    if p.endswith("assets/tester_config.json"):
        return "tester_config.json"
    return None


def extract_build(name, data=None, folder=None):
    """Copy the models, labels and settings of a build to builds/<name>/ and return that folder."""
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", name)[:60] or "build"
    out = os.path.join(BUILDS_DIR, safe)
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(os.path.join(out, "models"), exist_ok=True)
    count = 0
    if folder:
        for root, _dirs, files in os.walk(folder):
            for f in files:
                full = os.path.join(root, f)
                dest = _wanted(full)
                if dest:
                    shutil.copy(full, os.path.join(out, dest))
                    count += 1
    else:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for info in z.infolist():
                dest = _wanted(info.filename)
                if dest and not info.is_dir():
                    with z.open(info) as src, open(os.path.join(out, dest), "wb") as dst:
                        shutil.copyfileobj(src, dst)
                    count += 1
    if count == 0:
        raise ValueError("No models found in this build (looked for assets/models/*.tflite)")
    return out


def model_role(path):
    """What a .tflite is, from its tensor shapes (the file names say nothing)."""
    it = load_interpreter(path)
    ins = [int(v) for v in it.get_input_details()[0]["shape"]]
    outs = [len(o["shape"]) for o in it.get_output_details()]
    if len(ins) != 4:
        return "other"
    if ins[3] == 3 and 3 in outs:
        return "segmentation" if 4 in outs else "detector"
    if ins[3] == 3 and 2 in outs:
        return "classifier"
    if ins[3] == 1 and 3 in outs:
        return "crnn"                      # OCR: whole text line + CTC
    if ins[3] == 1 and 2 in outs:
        return "word" if ins[1] != ins[2] else "cnn"     # whole-word model (32x256) / per-character (square)
    return "other"


def describe_build(folder):
    """Tasks, classifier, OCR and segmentation models of an extracted build, ready to fill the form."""
    mdir = os.path.join(folder, "models")

    def read_json(path, default):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return default

    manifest = read_json(os.path.join(folder, "models_manifest.json"), [])
    config = read_json(os.path.join(folder, "tester_config.json"), {})

    def sibling(tflite_name, prefix, ext):
        """labels_N.txt / charset_N.txt / meta_N.json next to model_N.tflite ('' if missing)."""
        p = os.path.join(mdir, tflite_name.replace("model_", prefix).replace(".tflite", ext))
        return p if os.path.exists(p) else ""

    roles = {}
    for f in sorted(os.listdir(mdir)):
        if f.lower().endswith(".tflite"):
            try:
                roles[f] = model_role(os.path.join(mdir, f))
            except Exception as e:
                roles[f] = "unreadable: " + str(e)[:80]

    def first_with(role):
        return next((f for f, r in roles.items() if r == role), None)

    # tester_config.json (new builds) names the models; old builds: found by shape
    def named(key):
        c = (config.get(key) or {})
        t = os.path.basename(c.get("tflite") or "")
        return t if t in roles else None

    cls_file = os.path.basename((config.get("classifier") or {}).get("tflite") or "") or first_with("classifier")
    rec_file = named("ocr_recognizer") or first_with("crnn") or first_with("cnn")
    word_file = named("ocr_word") or first_with("word")
    task_dets = {os.path.basename(t.get("tflite_path") or "") for t in manifest}
    charonly_file = named("ocr_charonly")
    if not charonly_file:
        for f, r in roles.items():
            if r == "detector" and f not in task_dets:
                if read_lines(sibling(f, "labels_", ".txt") or os.devnull) == ["char"]:
                    charonly_file = f

    def path_of(f):
        return os.path.join(mdir, f) if f and os.path.exists(os.path.join(mdir, f)) else ""

    classifier = {"tflite": path_of(cls_file), "labels": sibling(cls_file, "labels_", ".txt")} if path_of(cls_file) else None
    recognizer = ({"kind": roles[rec_file], "tflite": path_of(rec_file), "charset": sibling(rec_file, "charset_", ".txt"),
                   "meta": sibling(rec_file, "meta_", ".json")} if path_of(rec_file) else None)
    word = ({"tflite": path_of(word_file), "labels": sibling(word_file, "charset_", ".txt"),
             "meta": sibling(word_file, "meta_", ".json")} if path_of(word_file) else None)
    charonly = ({"tflite": path_of(charonly_file), "labels": sibling(charonly_file, "labels_", ".txt")}
                if path_of(charonly_file) else None)

    ocr_enabled = bool(config.get("ocr_enabled")) or bool(recognizer or word)
    threshold = config.get("confidence_threshold", 0.5)
    if ocr_enabled:        # the app lowers the detector threshold to 0.25 (at most) in OCR apps
        threshold = config.get("ocr_detector_threshold", min(threshold, 0.25))

    tasks = []
    for t in manifest:
        det = os.path.basename(t.get("tflite_path") or "")
        classify, ocr = {}, {}
        for cname, c in (t.get("classOcrConfig") or {}).items():
            if c.get("classifyEnabled") and c.get("classifyPassLabel"):
                classify[cname] = {"pass_label": c["classifyPassLabel"],
                                   "min_conf": c.get("classifyMinConf", 0.5),
                                   "margin": c.get("classifyMargin", 0.12)}
            if c.get("ocrEnabled"):
                ocr[cname] = {"engine": c.get("ocrEngine") or "mlkit", "target": c.get("ocrTargetText") or "",
                              "match": c.get("ocrMatchMode") or "exact"}
        tasks.append({
            "name": t.get("name") or det,
            "detector_tflite": path_of(det),
            "detector_labels": sibling(det, "labels_", ".txt") if det else "",
            "detector_role": roles.get(det, ""),
            "light_filter": t.get("light_filter") or "none",
            "mandatory_classes": ", ".join(t.get("mandatoryClasses") or []),
            "ignored_classes": ", ".join(t.get("ignoredClasses") or []),
            "classify": classify,
            "ocr": ocr,
        })
    return {
        "app_name": config.get("app_name", ""),
        "detector_threshold": threshold,
        "has_config": bool(config),
        "ocr_enabled": ocr_enabled,
        "classifier": classifier,
        "recognizer": recognizer,
        "word": word,
        "charonly": charonly,
        "tasks": tasks,
        "models": roles,
    }


# ---------- web ----------
app = Flask(__name__)


@app.route("/builds")
def builds_list():
    """Builds already inside builds/ (a Tester Pack brings one), newest first."""
    if not os.path.isdir(BUILDS_DIR):
        return jsonify([])
    names = [n for n in os.listdir(BUILDS_DIR) if os.path.isdir(os.path.join(BUILDS_DIR, n, "models"))]
    names.sort(key=lambda n: os.path.getmtime(os.path.join(BUILDS_DIR, n)), reverse=True)
    return jsonify(names)


@app.route("/open_build")
def open_build_route():
    name = os.path.basename(request.args.get("name", ""))
    folder = os.path.join(BUILDS_DIR, name)
    if not name or not os.path.isdir(os.path.join(folder, "models")):
        return jsonify({"error": "Build not found"}), 404
    try:
        return jsonify(describe_build(folder))
    except Exception as e:
        return jsonify({"error": str(e)}), 400


@app.route("/load_build", methods=["POST"])
def load_build_route():
    try:
        f = request.files.get("build")
        folder = request.form.get("folder", "").strip().strip('"')
        if f is not None and f.filename:
            out = extract_build(os.path.splitext(f.filename)[0], data=f.read())
        elif folder and os.path.isdir(folder):
            out = extract_build(os.path.basename(folder.rstrip("/\\")), folder=folder)
        else:
            return jsonify({"error": "Choose an .apk / .zip file or give an exported folder path"}), 400
        return jsonify(describe_build(out))
    except Exception as e:
        import traceback

        return jsonify({"error": str(e), "trace": traceback.format_exc()}), 400


@app.route("/")
def index():
    return send_file(os.path.join(HERE, "index.html"))


@app.route("/settings")
def settings_get():
    return jsonify({"settings": load_settings(), "filters": ["none"] + sorted(FILTERS.keys())})


@app.route("/analyse", methods=["POST"])
def analyse_route():
    s = load_settings()
    incoming = json.loads(request.form.get("settings", "{}"))
    for k, default in DEFAULTS.items():
        if k in incoming:
            s[k] = type(default)(incoming[k]) if not isinstance(default, str) else (str(incoming[k]) if k == 'ocr_config' else str(incoming[k]).strip().strip('"'))
    save_settings(s)
    photo = request.files.get("photo")
    if photo is None:
        return jsonify({"error": "No photo uploaded"}), 400
    try:
        return jsonify(analyse(photo.read(), s))
    except Exception as e:
        import traceback

        return jsonify({"error": str(e), "trace": traceback.format_exc()}), 400


if __name__ == "__main__":
    print("Open http://localhost:5055")
    app.run(host="127.0.0.1", port=5055, debug=False)
