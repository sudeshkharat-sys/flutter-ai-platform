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

HERE = os.path.dirname(os.path.abspath(__file__))
SETTINGS_FILE = os.path.join(HERE, "settings.json")
BUILDS_DIR = os.path.join(HERE, "builds")

# ---------- light filters (same python code as lighting_test) ----------
FILTERS = {}
try:
    sys.path.insert(0, os.path.join(HERE, "..", "lighting_test"))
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


def run_detector(interp, photo, labels, threshold, log):
    inp = interp.get_input_details()[0]
    size = int(inp["shape"][1])
    stretched = photo.resize((size, size), Image.BILINEAR)
    x = (np.asarray(stretched, dtype=np.float32) / 255.0)[None, ...]
    interp.set_tensor(inp["index"], x)
    interp.invoke()

    raw = None
    for o in interp.get_output_details():
        if len(o["shape"]) == 3 and raw is None:
            raw = interp.get_tensor(o["index"])[0]
    if raw is None:
        log.add("Detector: no [1, a, b] output found")
        return []
    a, b = raw.shape
    if b == 6 and a > 6 and len(labels) != 2:
        log.add("Detector: this looks like an end-to-end export ([1, N, 6]); not supported by this tester")
        return []
    pred = raw if a < b else raw.T           # -> [4 + N, boxes]
    n_cls = min(len(labels), pred.shape[0] - 4)
    scores = pred[4:4 + n_cls]
    class_id = scores.argmax(axis=0)
    conf = scores.max(axis=0)
    sample = min(pred.shape[1], 200)
    coord_scale = float(size) if max(pred[0, :sample].max(), pred[1, :sample].max()) > 1.5 else 1.0
    log.add(f"Detector: input {size}x{size}, output {list(raw.shape)}, coords {'pixels' if coord_scale > 1 else '0..1'}")

    dets = []
    for i in np.where(conf >= threshold)[0]:
        cx, cy, w, h = (float(pred[k, i]) for k in range(4))
        left, top = (cx - w / 2) / coord_scale, (cy - h / 2) / coord_scale
        dets.append({
            "cls": labels[class_id[i]] if class_id[i] < len(labels) else f"unknown (id:{class_id[i]})",
            "conf": float(conf[i]),
            "box": (left, top, left + w / coord_scale, top + h / coord_scale),
        })
    return nms(dets, 0.45)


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
    im = photo.copy()
    d = ImageDraw.Draw(im)
    lw = max(2, im.width // 250)
    for det in dets:
        l, t, r, b = det["box"]
        box = (l * im.width, t * im.height, r * im.width, b * im.height)
        color = (0, 200, 0) if det["cls"] in mandatory else ((150, 150, 150) if det["cls"] in ignored else (220, 30, 30))
        d.rectangle(box, outline=color, width=lw)
        text = f"{det['cls']} {det['conf'] * 100:.0f}%"
        tw = d.textlength(text)
        d.rectangle((box[0], box[1] - 14, box[0] + tw + 4, box[1]), fill=color)
        d.text((box[0] + 2, box[1] - 13), text, fill=(255, 255, 255))
    return im


# ---------- the whole run ----------
def analyse_variant(name, det_photo, original, filtered, s, det_interp, det_labels, cls_interp, cls_labels, log):
    """One run of detector (+ classifier) on [det_photo]. The classifier crops come from [original]."""
    log.add(f"--- {name} ---")
    dets = run_detector(det_interp, det_photo, det_labels, s["detector_threshold"], log)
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

    mandatory, ignored = split_names(s["mandatory_classes"]), split_names(s["ignored_classes"])
    found = {d["cls"] for d in dets}
    missing = [c for c in mandatory if c not in found]
    fail_found = [d["cls"] for d in dets if mandatory and d["cls"] not in mandatory and d["cls"] not in ignored]
    cls_fail = [p["class"] for p in panels if p["pass"] is not True]
    ok = not missing and not fail_found and not cls_fail
    log.add(f"Result: {'OK' if ok else 'NOT OK'}   missing mandatory: {missing}   fail classes found: {sorted(set(fail_found))}"
            f"   classifier not passing: {cls_fail}")
    return {
        "name": name,
        "image": to_b64(draw_boxes(det_photo, dets, ignored, mandatory)),
        "detections": [{"cls": d["cls"], "conf": d["conf"], "classifier": d.get("classifier")} for d in dets],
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
    det_interp = load_interpreter(s["detector_tflite"])

    cls_interp, cls_labels = None, []
    if s["classifier_tflite"]:
        if not os.path.exists(s["classifier_tflite"]):
            raise ValueError("Classifier .tflite path does not exist")
        cls_labels, cl_path = read_labels(s["classifier_tflite"], s["classifier_labels"])
        log.add(f"Classifier labels ({cl_path or 'NONE FOUND'}): {cls_labels}")
        cls_interp = load_interpreter(s["classifier_tflite"])
        log.add(f"Classifier input {cls_interp.get_input_details()[0]['shape'].tolist()}, "
                f"output {cls_interp.get_output_details()[0]['shape'].tolist()}")
    log.add(f"Settings: filter={s['light_filter']} detector>={s['detector_threshold']} "
            f"classifier>={s['classifier_min_conf']} margin={s['crop_margin']} pass label={s['pass_label'] or '-'}")

    variants = []
    # BEFORE: no filter (full photo straight to the detector)
    variants.append(analyse_variant("BEFORE (no filter)", original, original, None, s,
                                    det_interp, det_labels, cls_interp, cls_labels, log))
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
        variants.append(analyse_variant(f"AFTER ({s['light_filter']})", filtered, original, filtered, s,
                                        det_interp, det_labels, cls_interp, cls_labels, log))
    return {"variants": variants, "log": log.lines}


# ---------- load a build (.apk, exported project .zip, or the exported folder) ----------
def _wanted(path):
    """-> where to store this file inside builds/<name>/, or None if the tester does not need it."""
    p = path.replace("\\", "/")
    base = p.rsplit("/", 1)[-1]
    if "assets/models/" in p and base.lower().endswith((".tflite", ".txt")):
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


def describe_build(folder):
    """Tasks + classifier of an extracted build, ready to fill the form."""
    mdir = os.path.join(folder, "models")

    def read_json(name, default):
        try:
            with open(os.path.join(folder, name), encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return default

    manifest = read_json("models_manifest.json", [])
    config = read_json("tester_config.json", {})
    # every tflite: detector has a 3-dim output, classifier a 2-dim one
    kinds = {}
    for f in sorted(os.listdir(mdir)):
        if f.lower().endswith(".tflite"):
            try:
                o = load_interpreter(os.path.join(mdir, f)).get_output_details()[0]["shape"]
                kinds[f] = "detector" if len(o) == 3 else ("classifier" if len(o) == 2 else "other")
            except Exception as e:
                kinds[f] = "unreadable: " + str(e)[:80]

    def labels_for(tflite_name):
        p = os.path.join(mdir, tflite_name.replace("model_", "labels_").replace(".tflite", ".txt"))
        return p if os.path.exists(p) else ""

    # classifier: from tester_config.json, else the tflite with a 2-dim output
    cls_file = None
    if config.get("classifier"):
        cls_file = os.path.basename(config["classifier"]["tflite"])
    else:
        cls_file = next((f for f, k in kinds.items() if k == "classifier"), None)
    classifier = None
    if cls_file and os.path.exists(os.path.join(mdir, cls_file)):
        classifier = {"tflite": os.path.join(mdir, cls_file), "labels": labels_for(cls_file)}

    tasks = []
    for t in manifest:
        det = os.path.basename(t.get("tflite_path") or "")
        classify = {}
        for cname, c in (t.get("classOcrConfig") or {}).items():
            if c.get("classifyEnabled") and c.get("classifyPassLabel"):
                classify[cname] = {"pass_label": c["classifyPassLabel"],
                                   "min_conf": c.get("classifyMinConf", 0.5),
                                   "margin": c.get("classifyMargin", 0.12)}
        tasks.append({
            "name": t.get("name") or det,
            "detector_tflite": os.path.join(mdir, det) if det else "",
            "detector_labels": labels_for(det) if det else "",
            "light_filter": t.get("light_filter") or "none",
            "mandatory_classes": ", ".join(t.get("mandatoryClasses") or []),
            "ignored_classes": ", ".join(t.get("ignoredClasses") or []),
            "classify": classify,
        })
    return {
        "app_name": config.get("app_name", ""),
        "detector_threshold": config.get("confidence_threshold", 0.5),
        "has_config": bool(config),
        "classifier": classifier,
        "tasks": tasks,
        "models": kinds,
    }


# ---------- web ----------
app = Flask(__name__)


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
            s[k] = type(default)(incoming[k]) if not isinstance(default, str) else str(incoming[k]).strip().strip('"')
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
