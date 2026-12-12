"""
lighting_test.py -- offline test: does fixing the light help to tell black from gray?

What it does
    For every image in a folder it makes several "fixed light" versions, keeps the colors,
    and saves them next to the original so you can compare by eye.
    Optionally it also runs your YOLO .pt model on every version and writes what it found.

Versions made (all keep color except gray and bw):
    original   the photo as it is
    gray       plain grayscale (for comparison)
    bw         black / white (Otsu threshold) (for comparison)
    gamma      brightness corrected so the average is in the middle
    clahe      local contrast on the brightness channel only
    flat       background division: the blurred photo (= the light) is divided out
    flat_clahe flat first, then clahe (my first guess for the best one)
    retinex    multi scale retinex on the brightness channel
  more black-and-white versions:
    red_ch / green_ch / blue_ch   one colour channel as a gray picture
    value      brightest of the three colours (HSV V)
    lightness  the L (lightness) channel
    gray_flat / gray_clahe / gray_flat_clahe   the gray picture with the same fixes
    stretch    gray picture stretched from darkest 2 percent to brightest 2 percent
    edges      only the outlines
  extra light fixes (more_filters.py):
    sk_clahe / rolling_ball      scikit-image CLAHE and rolling-ball background removal
    homomorphic                  log + frequency filter, damps the slow light
    flash_fix / shadow_lift      pull glare down / lift shadow up (flash: black->gray, shadow: gray->black)
    light_balance                both of the above together
    flat_edge                    flat with a bilateral light map (keeps hard shadow edges)
    gray_world                   white balance only

Three groups (choose with --group, or the Group box in the window):
    colour   earlier fixes that keep the colours: gamma, clahe, flat, flat_clahe, retinex
    new      the 8 newer fixes (also colour kept): sk_clahe, rolling_ball, homomorphic, flash_fix,
             shadow_lift, light_balance, flat_edge, gray_world
    bw       black-and-white (monochrome) versions
    all      everything (default)

How to run (from this folder)
    python lighting_test.py --images my_photos --out results
    python lighting_test.py --images my_photos --out results --model best.pt
    python lighting_test.py --images my_photos --out results --roi-black 100,80,60,60 --roi-gray 300,80,60,60

    --roi-black / --roi-gray = x,y,width,height of a small box on a black part and on a gray part
    (same position in every image). The tool then prints how far apart their brightness is for
    every version. A BIGGER gap means black and gray are easier to tell apart.

Output (in the --out folder)
    <name>_sheet.jpg      all versions of one image side by side, with names
    versions/<method>/    each version as its own image
    summary.csv           (only with --model) what the model found in every version
"""

import argparse
import csv
import os

import cv2
import numpy as np

METHODS = ["original", "gray", "bw", "gamma", "clahe", "flat", "flat_clahe", "retinex",
           "red_ch", "green_ch", "blue_ch", "value", "lightness",
           "gray_flat", "gray_clahe", "gray_flat_clahe", "stretch", "edges"]

# extra light fixes (see more_filters.py)
from more_filters import NEW_METHODS, NEW_MAKERS
METHODS = METHODS + NEW_METHODS

# Three groups so the kinds are never mixed up when you check by eye:
#   colour  = the earlier fixes that KEEP the colours (gamma, clahe, flat, flat_clahe, retinex)
#   new     = the 8 newer fixes from more_filters.py (they keep the colours too)
#   bw      = the result is a black-and-white (monochrome) picture
# "original" is in every group, to compare against.
BW_METHODS = ["gray", "bw", "red_ch", "green_ch", "blue_ch", "value", "lightness",
              "gray_flat", "gray_clahe", "gray_flat_clahe", "stretch", "edges"]
COLOUR_METHODS = [m for m in METHODS if m != "original" and m not in BW_METHODS and m not in NEW_METHODS]
GROUPS = {
    "all": METHODS,
    "colour": ["original"] + COLOUR_METHODS,
    "new": ["original"] + NEW_METHODS,
    "bw": ["original"] + BW_METHODS,
}
GROUP_NAMES = {"all": "All", "colour": "Colour kept (earlier)", "new": "New fixes (8)", "bw": "Black & white"}


# ---------- helpers: work on the brightness (L) channel so the colors stay ----------

def split_lab(img):
    lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB)
    l, a, b = cv2.split(lab)
    return l, a, b


def join_lab(l, a, b):
    lab = cv2.merge([l, a, b])
    return cv2.cvtColor(lab, cv2.COLOR_LAB2BGR)


def to_uint8(x):
    return np.clip(x, 0, 255).astype(np.uint8)


# ---------- the versions ----------

def make_gray(img):
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    return cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)


def make_bw(img):
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    _, bw = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    return cv2.cvtColor(bw, cv2.COLOR_GRAY2BGR)


def make_gamma(img):
    l, a, b = split_lab(img)
    mean = max(1.0, min(254.0, float(l.mean())))
    gamma = np.log(0.5) / np.log(mean / 255.0)      # makes the average brightness about 128
    new_l = 255.0 * (l / 255.0) ** gamma
    return join_lab(to_uint8(new_l), a, b)


def make_clahe(img):
    l, a, b = split_lab(img)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    return join_lab(clahe.apply(l), a, b)


def make_flat(img):
    # the heavily blurred photo shows only the light (bright and dark patches)
    l, a, b = split_lab(img)
    l = l.astype(np.float32)
    sigma = max(img.shape[0], img.shape[1]) / 6.0
    light = cv2.GaussianBlur(l, (0, 0), sigma)
    light = np.maximum(light, 1.0)
    new_l = l / light * float(light.mean())          # divide the light out, keep the overall level
    return join_lab(to_uint8(new_l), a, b)


def make_flat_clahe(img):
    return make_clahe(make_flat(img))


def make_retinex(img):
    l, a, b = split_lab(img)
    l = l.astype(np.float32) + 1.0
    total = np.zeros_like(l)
    sigmas = [15, 80, 250]
    for sigma in sigmas:
        total += np.log(l) - np.log(cv2.GaussianBlur(l, (0, 0), sigma) + 1.0)
    total /= len(sigmas)
    low, high = np.percentile(total, 1), np.percentile(total, 99)    # stretch to 0..255
    new_l = (total - low) / max(high - low, 1e-6) * 255.0
    return join_lab(to_uint8(new_l), a, b)


# ---------- more black-and-white (monochrome) versions ----------

def gray_to_bgr(g):
    return cv2.cvtColor(to_uint8(g), cv2.COLOR_GRAY2BGR)


def make_channel(img, index):
    # one colour channel as a gray picture (OpenCV order is B, G, R: 0 = blue, 1 = green, 2 = red)
    return gray_to_bgr(img[:, :, index])


def make_value(img):
    # the brightest of the three colours at every pixel (HSV "value")
    return gray_to_bgr(cv2.cvtColor(img, cv2.COLOR_BGR2HSV)[:, :, 2])


def make_lightness(img):
    l, a, b = split_lab(img)
    return gray_to_bgr(l)


def make_gray_flat(img):
    return make_flat(make_gray(img))


def make_gray_clahe(img):
    return make_clahe(make_gray(img))


def make_gray_flat_clahe(img):
    return make_clahe(make_flat(make_gray(img)))


def make_stretch(img):
    # gray picture stretched so the darkest 2 percent is black and the brightest 2 percent is white
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.float32)
    low, high = np.percentile(gray, 2), np.percentile(gray, 98)
    return gray_to_bgr((gray - low) / max(high - low, 1.0) * 255.0)


def make_edges(img):
    # only the outlines (where brightness changes), which a shadow or flash changes much less
    gray = cv2.GaussianBlur(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), (0, 0), 1.2).astype(np.float32)
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1)
    mag = cv2.magnitude(gx, gy)
    return gray_to_bgr(mag / max(float(np.percentile(mag, 99)), 1.0) * 255.0)


MAKERS = {
    "original": lambda img: img.copy(),
    "gray": make_gray,
    "bw": make_bw,
    "gamma": make_gamma,
    "clahe": make_clahe,
    "flat": make_flat,
    "flat_clahe": make_flat_clahe,
    "retinex": make_retinex,
    "red_ch": lambda img: make_channel(img, 2),
    "green_ch": lambda img: make_channel(img, 1),
    "blue_ch": lambda img: make_channel(img, 0),
    "value": make_value,
    "lightness": make_lightness,
    "gray_flat": make_gray_flat,
    "gray_clahe": make_gray_clahe,
    "gray_flat_clahe": make_gray_flat_clahe,
    "stretch": make_stretch,
    "edges": make_edges,
}
MAKERS.update(NEW_MAKERS)


# ---------- extras ----------

def parse_box(text):
    if not text:
        return None
    x, y, w, h = [int(v) for v in text.split(",")]
    return x, y, w, h


def mean_brightness(img, box):
    x, y, w, h = box
    part = img[y:y + h, x:x + w]
    return float(cv2.cvtColor(part, cv2.COLOR_BGR2GRAY).mean())


def label_image(img, text, width):
    scale = width / img.shape[1]
    small = cv2.resize(img, (width, max(1, int(img.shape[0] * scale))))
    bar = np.full((30, width, 3), 40, np.uint8)
    cv2.putText(bar, text, (8, 21), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1, cv2.LINE_AA)
    return np.vstack([bar, small])


def make_sheet(versions, columns=4, tile_width=420):
    tiles = [label_image(img, name, tile_width) for name, img in versions]
    height = max(t.shape[0] for t in tiles)
    padded = []
    for t in tiles:
        pad = np.full((height - t.shape[0], tile_width, 3), 255, np.uint8)
        padded.append(np.vstack([t, pad]))
    while len(padded) % columns:
        padded.append(np.full((height, tile_width, 3), 255, np.uint8))
    rows = [np.hstack(padded[i:i + columns]) for i in range(0, len(padded), columns)]
    return np.vstack(rows)


def run_model(model, img, conf):
    """-> (annotated image, text like 'clip 0.91; logo 0.55', number of detections)"""
    result = model(img, conf=conf, verbose=False)[0]
    found = []
    for box in result.boxes:
        found.append(f"{result.names[int(box.cls)]} {float(box.conf):.2f}")
    return result.plot(), "; ".join(found), len(found)


# ---------- main ----------

def main():
    parser = argparse.ArgumentParser(description="Try light fixes on photos and compare them.")
    parser.add_argument("--images", required=True, help="folder with your photos")
    parser.add_argument("--out", default="results", help="folder for the results")
    parser.add_argument("--group", default="all", choices=["all", "colour", "new", "bw"],
                        help="which versions to make: colour (earlier colour-kept fixes), new (the 8 newer fixes), bw (black and white) or all (default)")
    parser.add_argument("--model", default="", help="optional YOLO .pt to run on every version")
    parser.add_argument("--conf", type=float, default=0.5, help="model confidence (default 0.5)")
    parser.add_argument("--roi-black", default="", help="x,y,w,h of a box on a black part")
    parser.add_argument("--roi-gray", default="", help="x,y,w,h of a box on a gray part")
    args = parser.parse_args()
    methods = GROUPS[args.group]

    names = sorted(f for f in os.listdir(args.images) if f.lower().endswith((".jpg", ".jpeg", ".png", ".bmp")))
    if not names:
        print(f"No images found in {args.images}")
        return
    os.makedirs(args.out, exist_ok=True)
    for method in methods:
        os.makedirs(os.path.join(args.out, "versions", method), exist_ok=True)

    model = None
    if args.model:
        from ultralytics import YOLO          # only needed when a model is given
        model = YOLO(args.model)

    black_box, gray_box = parse_box(args.roi_black), parse_box(args.roi_gray)
    rows = []
    gaps = {m: [] for m in methods}

    for name in names:
        img = cv2.imread(os.path.join(args.images, name))
        if img is None:
            print(f"Cannot read {name}, skipped")
            continue
        stem = os.path.splitext(name)[0]
        print(f"\n{name}")
        sheet_items = []
        for method in methods:
            version = MAKERS[method](img)
            cv2.imwrite(os.path.join(args.out, "versions", method, stem + ".jpg"), version)
            shown = version
            note = ""
            if model is not None:
                shown, found, count = run_model(model, version, args.conf)
                rows.append([name, method, count, found])
                note = f"  model found {count}: {found}"
            if black_box and gray_box:
                black = mean_brightness(version, black_box)
                gray = mean_brightness(version, gray_box)
                gaps[method].append(gray - black)
                note += f"  black={black:.0f} gray={gray:.0f} gap={gray - black:+.0f}"
            print(f"  {method:<11}{note}")
            sheet_items.append((method, shown))
        cv2.imwrite(os.path.join(args.out, stem + "_sheet.jpg"), make_sheet(sheet_items))

    if rows:
        path = os.path.join(args.out, "summary.csv")
        with open(path, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["image", "method", "detections", "found"])
            writer.writerows(rows)
        print(f"\nModel results saved: {path}")

    if black_box and gray_box:
        print("\nAverage gap (gray minus black brightness) over all images - bigger = easier to tell apart:")
        for method in methods:
            if gaps[method]:
                print(f"  {method:<11}{sum(gaps[method]) / len(gaps[method]):+.1f}")

    print(f"\nDone. Open the *_sheet.jpg files in {args.out} to compare the versions.")


if __name__ == "__main__":
    main()
