"""
score_filters.py -- stress test every light fix with FAKE flash and FAKE shadow.

Why: real bad photos are rare, and then you do not know the right answer. Here we take a CLEAN photo
(black part + gray part, good light) and add the two real problems on purpose, on exactly the right spot:

    flash   a bright glare patch on the BLACK part  (black looks gray)
    shadow  a dark patch on the GRAY part           (gray looks black)

For every filter it measures  gap = gray brightness - black brightness  in the two boxes.
A good filter keeps the gap big in all three cases (clean, flash, shadow).

Run (from this folder):
    python score_filters.py --images clean_photos --roi-black 100,80,60,60 --roi-gray 300,80,60,60

    --roi-black / --roi-gray   x,y,width,height of a box on the black part / on the gray part
    --out folder               saves the fake photos and a sheet of every filter (default score_out)
    --albu                     also makes extra random versions with the albumentations library
                               (RandomShadow, RandomSunFlare) to look at by eye or run the model on

Output: a table sorted best first.
    clean / flash / shadow   the gap after the filter in each case
    keep %                   worst gap divided by the clean gap  (100 = the fake light did no harm)
Judge by eye too (open the sheet) and run your model with lighting_test.py --model on score_out/fake.
"""

import argparse
import os

import cv2
import numpy as np

from lighting_test import METHODS, MAKERS, parse_box, mean_brightness, make_sheet


# ---------- the fake light problems ----------

def add_flash(img, box, strength=70):
    """Bright glare patch centred on the box (black -> gray)."""
    x, y, w, h = box
    rows, cols = img.shape[:2]
    yy, xx = np.mgrid[0:rows, 0:cols].astype(np.float32)
    sigma = max(w, h) * 1.5
    blob = np.exp(-(((xx - (x + w / 2)) ** 2) + ((yy - (y + h / 2)) ** 2)) / (2 * sigma ** 2))
    out = img.astype(np.float32) + blob[:, :, None] * strength
    return np.clip(out, 0, 255).astype(np.uint8)


def add_shadow(img, box, factor=0.4, soft=False):
    """Dark patch over the box (gray -> black). soft=True gives a blurred edge, False a hard edge."""
    x, y, w, h = box
    mask = np.zeros(img.shape[:2], np.float32)
    pad = max(w, h)
    cv2.rectangle(mask, (x - pad, y - pad), (x + w + pad, y + h + pad), 1.0, -1)
    if soft:
        mask = cv2.GaussianBlur(mask, (0, 0), pad / 2.0)
    scale = 1.0 - mask * (1.0 - factor)
    return np.clip(img.astype(np.float32) * scale[:, :, None], 0, 255).astype(np.uint8)


def albumentations_versions(img, seed):
    """Random shadow and sun flare from the albumentations library (placed at random)."""
    import albumentations as A
    shadow = A.Compose([A.RandomShadow(shadow_roi=(0, 0, 1, 1), num_shadows_limit=(1, 2),
                                        shadow_dimension=5, p=1.0)], seed=seed)
    flare = A.Compose([A.RandomSunFlare(flare_roi=(0, 0, 1, 0.5), src_radius=150, p=1.0)], seed=seed)
    rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
    return {
        "albu_shadow": cv2.cvtColor(shadow(image=rgb)["image"], cv2.COLOR_RGB2BGR),
        "albu_flare": cv2.cvtColor(flare(image=rgb)["image"], cv2.COLOR_RGB2BGR),
    }


# ---------- main ----------

def main():
    parser = argparse.ArgumentParser(description="Score every light fix with fake flash and shadow.")
    parser.add_argument("--images", required=True, help="folder with CLEAN photos (good light)")
    parser.add_argument("--roi-black", required=True, help="x,y,w,h of a box on a black part")
    parser.add_argument("--roi-gray", required=True, help="x,y,w,h of a box on a gray part")
    parser.add_argument("--out", default="score_out", help="folder for the fake photos and sheets")
    parser.add_argument("--values", action="store_true",
                        help="also print the ACTUAL black and gray brightness (0-255) of every fix in every case")
    parser.add_argument("--albu", action="store_true", help="also make albumentations random versions")
    args = parser.parse_args()

    black_box, gray_box = parse_box(args.roi_black), parse_box(args.roi_gray)
    names = sorted(f for f in os.listdir(args.images) if f.lower().endswith((".jpg", ".jpeg", ".png", ".bmp")))
    if not names:
        print(f"No images found in {args.images}")
        return
    fake_dir = os.path.join(args.out, "fake")
    os.makedirs(fake_dir, exist_ok=True)

    conditions = ["clean", "flash", "shadow_hard", "shadow_soft"]
    gaps = {m: {c: [] for c in conditions} for m in METHODS}
    values = {m: {c: [] for c in conditions} for m in METHODS}     # (black, gray) brightness

    for number, name in enumerate(names):
        clean = cv2.imread(os.path.join(args.images, name))
        if clean is None:
            print(f"Cannot read {name}, skipped")
            continue
        stem = os.path.splitext(name)[0]
        fakes = {
            "clean": clean,
            "flash": add_flash(clean, black_box),
            "shadow_hard": add_shadow(clean, gray_box, soft=False),
            "shadow_soft": add_shadow(clean, gray_box, soft=True),
        }
        for cond, fake in fakes.items():
            cv2.imwrite(os.path.join(fake_dir, f"{stem}__{cond}.jpg"), fake)
        if args.albu:
            for cond, fake in albumentations_versions(clean, number + 1).items():
                cv2.imwrite(os.path.join(fake_dir, f"{stem}__{cond}.jpg"), fake)

        for method in METHODS:
            for cond, fake in fakes.items():
                version = MAKERS[method](fake)
                black = mean_brightness(version, black_box)
                gray = mean_brightness(version, gray_box)
                gaps[method][cond].append(gray - black)
                values[method][cond].append((black, gray))

        # sheet for the first photo with the worst case (flash) so you can look at it
        if number == 0:
            items = [(m, MAKERS[m](fakes["flash"])) for m in METHODS]
            cv2.imwrite(os.path.join(args.out, f"{stem}_flash_sheet.jpg"), make_sheet(items))
            items = [(m, MAKERS[m](fakes["shadow_hard"])) for m in METHODS]
            cv2.imwrite(os.path.join(args.out, f"{stem}_shadow_sheet.jpg"), make_sheet(items))

    # ---- table ----
    rows = []
    for method in METHODS:
        avg = {c: float(np.mean(gaps[method][c])) for c in conditions}
        worst = min(avg["flash"], avg["shadow_hard"], avg["shadow_soft"])
        keep = 100.0 * worst / avg["clean"] if avg["clean"] > 1 else float("nan")
        rows.append((method, avg, keep))
    rows.sort(key=lambda r: (np.nan_to_num(r[2], nan=-999.0)), reverse=True)

    print(f"\n{'filter':<16}{'clean':>8}{'flash':>8}{'shadow_h':>10}{'shadow_s':>10}{'keep %':>9}")
    for method, avg, keep in rows:
        print(f"{method:<16}{avg['clean']:>+8.0f}{avg['flash']:>+8.0f}{avg['shadow_hard']:>+10.0f}"
              f"{avg['shadow_soft']:>+10.0f}{keep:>9.0f}")
    if args.values:
        print("\nACTUAL brightness (0-255) as black/gray in each case. Good fix: the clean column stays close to the original's,")
        print("and the flash / shadow columns come back close to the clean column (black stays low, gray stays higher).")
        print(f"\n{'filter':<16}" + "".join(f"{c:>16}" for c in conditions))
        for method in METHODS:
            line = f"{method:<16}"
            for c in conditions:
                pairs = np.array(values[method][c])
                line += f"{pairs[:, 0].mean():>9.0f}/{pairs[:, 1].mean():<5.0f}"
            print(line)
    print("\nbigger gap = easier to tell black from gray.  keep % near 100 or more = the fake light did no harm.")
    print(f"Fake photos: {fake_dir}   Sheets: {args.out}")


if __name__ == "__main__":
    main()
