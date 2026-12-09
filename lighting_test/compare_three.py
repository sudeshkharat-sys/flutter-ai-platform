"""
compare_three.py -- compare 3 pictures of the SAME photo to find where the phone filter differs.

  1. the original photo (the one you uploaded in MAI POC Camera)
  2. the picture made by the PC (lighting_test window: "Save original + this fix")
  3. the picture made by the phone (MAI POC Camera: <name>_flat.jpg)

Run (from this folder):
    python compare_three.py original.jpg pc_flat.jpg phone_flat.jpg
    python compare_three.py original.jpg pc_gray_flat.jpg phone_gray_flat.jpg --method gray_flat

It prints what is different and saves two pictures in the folder compare_out:
    compare_out/sheet.jpg   original | PC | phone | difference (PC vs phone, brighter = bigger difference)
    compare_out/diff.png    only the difference
"""

import argparse
import os

import cv2
import numpy as np

import flat_dart_check
from lighting_test import MAKERS


def read(path):
    img = cv2.imread(path)
    if img is None:
        raise SystemExit("Cannot read " + path)
    return img


def lightness(img):
    return cv2.cvtColor(img, cv2.COLOR_BGR2LAB)[:, :, 0].astype(np.float32) * 100.0 / 255.0


def compare(a, b):
    """Numbers that say how different two same-size pictures are (0 = the same)."""
    diff = np.abs(a.astype(np.int16) - b.astype(np.int16))
    return {
        "mean": float(diff.mean()),
        "p95": float(np.percentile(diff, 95)),
        "max": int(diff.max()),
        "over8": float((diff.max(axis=2) > 8).mean() * 100.0),
    }


def line(label, a, b):
    if a.shape != b.shape:
        print(f"  {label:34s} different size, cannot compare ({a.shape[1]}x{a.shape[0]} vs {b.shape[1]}x{b.shape[0]})")
        return None
    c = compare(a, b)
    print(f"  {label:34s} mean {c['mean']:5.2f}   95% of pixels under {c['p95']:4.1f}   max {c['max']:3d}   "
          f"pixels off by more than 8: {c['over8']:5.2f}%")
    return c


def grid_table(pc, phone, rows=4, cols=4):
    """Average lightness difference (phone minus PC) for a rows x cols grid. + = phone brighter."""
    d = lightness(phone) - lightness(pc)
    h, w = d.shape
    print("  lightness difference per area (phone minus PC, + = phone is brighter):")
    for r in range(rows):
        cells = []
        for c in range(cols):
            part = d[r * h // rows:(r + 1) * h // rows, c * w // cols:(c + 1) * w // cols]
            cells.append(f"{part.mean():+6.1f}")
        print("    " + " ".join(cells))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("original")
    ap.add_argument("pc")
    ap.add_argument("phone")
    ap.add_argument("--method", default="flat", help="name of the fix, as in lighting_test.py (default flat)")
    ap.add_argument("--out", default="compare_out")
    args = ap.parse_args()

    original, pc, phone = read(args.original), read(args.pc), read(args.phone)

    print("Sizes (width x height):")
    for label, img in (("original", original), ("PC fix", pc), ("phone fix", phone)):
        print(f"  {label:10s} {img.shape[1]} x {img.shape[0]}")
    if not (original.shape == pc.shape == phone.shape):
        print("  -> The sizes are not all the same. If width and height are swapped, the phone turned the photo")
        print("     (EXIF rotation). If they are just smaller, a resize happened somewhere. Fix this first.")

    print("\nBrightness (L, 0-100) and contrast (spread of L):")
    for label, img in (("original", original), ("PC fix", pc), ("phone fix", phone)):
        L = lightness(img)
        print(f"  {label:10s} average {L.mean():5.1f}   spread {L.std():5.1f}")

    print("\nIs each file really the fix it should be?")
    expected = MAKERS[args.method](original)
    line("PC file vs fix made again here", pc, expected)
    if args.method == "flat":
        dart_way = flat_dart_check.flat(original)
        line("phone file vs the Dart steps (python)", phone, dart_way)
    line("phone file vs OpenCV fix", phone, expected)
    print("  (JPEG saving alone gives a mean of about 0.3 to 3, more for noisy photos. Compare the three lines: the file that is")
    print("   clearly worse than the others is the one that differs.)")

    print("\nPhone vs PC:")
    c = line("phone file vs PC file", phone, pc)
    if phone.shape == pc.shape:
        grid_table(pc, phone)

    os.makedirs(args.out, exist_ok=True)
    if phone.shape == pc.shape:
        diff = np.abs(phone.astype(np.int16) - pc.astype(np.int16)).max(axis=2)
        heat = cv2.applyColorMap(np.clip(diff * 8, 0, 255).astype(np.uint8), cv2.COLORMAP_JET)
        cv2.imwrite(os.path.join(args.out, "diff.png"), heat)
        tile = 500
        parts = []
        for img in (original, pc, phone, heat):
            s = tile / max(img.shape[:2])
            parts.append(cv2.resize(img, (int(img.shape[1] * s), int(img.shape[0] * s))))
        height = max(p.shape[0] for p in parts)
        parts = [cv2.copyMakeBorder(p, 0, height - p.shape[0], 0, 0, cv2.BORDER_CONSTANT) for p in parts]
        cv2.imwrite(os.path.join(args.out, "sheet.jpg"), np.hstack(parts))
        print(f"\nSaved {args.out}/sheet.jpg  (original | PC | phone | difference) and {args.out}/diff.png")

    if c is not None:
        print("\nWhat it means:")
        if c["mean"] < 1.5 and c["over8"] < 2:
            print("  The phone makes the same picture as the PC. The filter is matching.")
        elif c["mean"] < 4:
            print("  Close, but not the same. Look at the area table above: one area that is much brighter or")
            print("  darker means the light is estimated differently there.")
        else:
            print("  Clearly different. Check the 'Is each file really the fix it should be' lines: the file that is")
            print("  far from its own recomputed fix is the one that is wrong.")


if __name__ == "__main__":
    main()
