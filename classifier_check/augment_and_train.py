"""
Make a better Petrol / Diesel classifier from the pictures you ALREADY have.

Why: the cap text can be turned at any angle, but normal classifier training only flips and crops the
pictures. So we first make rotated + brightness-changed copies of every training picture, then train
with the left-right flip OFF (a flip mirrors the letters).

Folder layout (class name = folder name):
    my_data/
        train/petrol/*.jpg   train/diesel/*.jpg
        val/petrol/*.jpg     val/diesel/*.jpg

Run (PowerShell):
    pip install ultralytics pillow
    python augment_and_train.py --data D:\\my_data                 (make copies, then train)
    python augment_and_train.py --data D:\\my_data --only-augment  (just make the copies, look at them first)

The pictures should be CROPS made the same way the app makes them (the detector box grown by the same
margin), not full photos. The finished model is saved as runs\\classify\\...\\weights\\best.pt and
a .tflite is exported next to it. Then run compare_pt_tflite.py on it.
"""
import argparse
import random
import shutil
from pathlib import Path

from PIL import Image, ImageEnhance, ImageFilter, ImageStat

PICTURE_ENDINGS = (".jpg", ".jpeg", ".png")


def border_color(im):
    """Average colour of the picture edge: used to fill the corners that appear when we rotate."""
    w, h = im.size
    strip = max(2, min(w, h) // 20)
    parts = [im.crop((0, 0, w, strip)), im.crop((0, h - strip, w, h)),
             im.crop((0, 0, strip, h)), im.crop((w - strip, 0, w, h))]
    sums = [0, 0, 0]
    for part in parts:
        mean = ImageStat.Stat(part).mean
        for i in range(3):
            sums[i] += mean[i] / len(parts)
    return tuple(int(v) for v in sums)


def make_copy(im):
    """One changed copy: random turn (0-360), a little brightness / contrast change, sometimes blur."""
    angle = random.choice([0, 90, 180, 270, random.uniform(0, 360)])
    out = im.rotate(angle, expand=True, resample=Image.BICUBIC, fillcolor=border_color(im))
    out = ImageEnhance.Brightness(out).enhance(random.uniform(0.7, 1.3))
    out = ImageEnhance.Contrast(out).enhance(random.uniform(0.7, 1.3))
    if random.random() < 0.3:
        out = out.filter(ImageFilter.GaussianBlur(random.uniform(0.5, 1.5)))
    return out


def augment_folder(source, target, copies):
    """Copies every picture of source into target, plus `copies` changed versions of each."""
    count = 0
    for class_folder in sorted(p for p in source.iterdir() if p.is_dir()):
        out_folder = target / class_folder.name
        out_folder.mkdir(parents=True, exist_ok=True)
        for pic in sorted(class_folder.iterdir()):
            if pic.suffix.lower() not in PICTURE_ENDINGS:
                continue
            shutil.copy(pic, out_folder / pic.name)
            im = Image.open(pic).convert("RGB")
            for n in range(copies):
                make_copy(im).save(out_folder / f"{pic.stem}_aug{n}.jpg", quality=95)
                count += 1
    return count


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True, help="folder that has train/ and val/")
    ap.add_argument("--copies", type=int, default=10, help="changed copies made of every training picture")
    ap.add_argument("--imgsz", type=int, default=320, help="training picture size (the app reads it from the model)")
    ap.add_argument("--epochs", type=int, default=60)
    ap.add_argument("--model", default="yolov8n-cls.pt")
    ap.add_argument("--only-augment", action="store_true")
    args = ap.parse_args()

    data = Path(args.data)
    out = data.parent / (data.name + "_aug")
    if out.exists():
        shutil.rmtree(out)
    made = augment_folder(data / "train", out / "train", args.copies)
    # validation: the original pictures, plus ONE turned copy each, so the score shows the turned case too
    augment_folder(data / "val", out / "val", 1)
    print(f"Made {made} new training pictures in {out}")
    if args.only_augment:
        print("Look at a few of them, then run again without --only-augment.")
        return

    from ultralytics import YOLO
    model = YOLO(args.model)
    model.train(data=str(out), imgsz=args.imgsz, epochs=args.epochs,
                fliplr=0.0, flipud=0.0)   # flip OFF: it mirrors the letters
    best = Path(model.trainer.best)
    print("Best model:", best)
    YOLO(str(best)).export(format="tflite", imgsz=args.imgsz)
    print("Exported .tflite next to it. Check it with compare_pt_tflite.py")


if __name__ == "__main__":
    main()
