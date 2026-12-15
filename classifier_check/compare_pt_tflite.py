"""
Compare the classifier .pt (original) with its converted .tflite (what the app uses).

Why: the app said "Petrol 100%" for a diesel cap. If the .pt gives Diesel for the same picture
but the .tflite gives Petrol, the conversion (or the app's way of feeding the picture) is the problem.

Run (PowerShell), from this folder:
    pip install ultralytics tensorflow pillow numpy
    python compare_pt_tflite.py --pt D:\\path\\classifier_best.pt --tflite D:\\path\\model_1.tflite --images D:\\path\\crops

--images is a folder of pictures of JUST the region (for example crops of the cap, petrol and diesel ones).
Put the real answer in the file name (diesel_1.jpg, petrol_2.jpg) to see right/wrong at the end.
"""
import argparse
import os

import numpy as np
from PIL import Image


def app_input(path, size):
    """Same steps as the app: shorter side -> size, centre crop, RGB, 0..1, shape [1, size, size, 3]."""
    im = Image.open(path).convert("RGB")
    w, h = im.size
    scale = size / min(w, h)
    rw, rh = max(size, round(w * scale)), max(size, round(h * scale))
    im = im.resize((rw, rh), Image.BILINEAR)
    left, top = (rw - size) // 2, (rh - size) // 2
    im = im.crop((left, top, left + size, top + size))
    return (np.asarray(im, dtype=np.float32) / 255.0)[None, ...]


def softmax_if_needed(v):
    v = np.asarray(v, dtype=np.float64)
    if (v < 0).any() or abs(v.sum() - 1.0) > 0.05:
        e = np.exp(v - v.max())
        return e / e.sum()
    return v


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pt", required=True)
    ap.add_argument("--tflite", required=True)
    ap.add_argument("--images", required=True)
    args = ap.parse_args()

    from ultralytics import YOLO
    import tensorflow as tf

    pt = YOLO(args.pt)
    names = [pt.names[k] for k in sorted(pt.names.keys())]
    print("labels in the .pt (index order):", names)

    interp = tf.lite.Interpreter(model_path=args.tflite)
    interp.allocate_tensors()
    inp = interp.get_input_details()[0]
    out = interp.get_output_details()[0]
    print("tflite input shape:", inp["shape"], " output shape:", out["shape"])
    size = int(inp["shape"][1])

    files = sorted(f for f in os.listdir(args.images) if f.lower().endswith((".jpg", ".jpeg", ".png")))
    right_pt = right_tf = total = 0
    for f in files:
        path = os.path.join(args.images, f)
        r = pt.predict(path, imgsz=size, verbose=False)[0]
        p_pt = r.probs.data.cpu().numpy()

        interp.set_tensor(inp["index"], app_input(path, size))
        interp.invoke()
        p_tf = softmax_if_needed(interp.get_tensor(out["index"])[0])

        a, b = names[int(p_pt.argmax())], names[int(p_tf.argmax())]
        print(f"\n{f}")
        print("  .pt     :", ", ".join(f"{n} {p*100:.1f}%" for n, p in zip(names, p_pt)))
        print("  .tflite :", ", ".join(f"{n} {p*100:.1f}%" for n, p in zip(names, p_tf)))
        print("  SAME answer" if a == b else "  DIFFERENT answer  <-- conversion / input problem")
        truth = next((n for n in names if n.lower() in f.lower()), None)
        if truth:
            total += 1
            right_pt += a == truth
            right_tf += b == truth
    if total:
        print(f"\nRight answers out of {total}:  .pt = {right_pt}   .tflite = {right_tf}")


if __name__ == "__main__":
    main()
