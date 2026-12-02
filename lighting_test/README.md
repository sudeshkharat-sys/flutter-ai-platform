# Lighting test (black vs gray)

Offline test: does fixing the light make black and gray easier to tell apart? No app needed.

1. Put some real photos in a folder, for example `my_photos` (include bad flash / shadow ones).
2. Install once: `pip install -r requirements.txt`
3. Run:

```
python lighting_test.py --images my_photos --out results
```

With your YOLO model, to see what it detects in every version:

```
python lighting_test.py --images my_photos --out results --model best.pt
```

With two small boxes, one on a black part and one on a gray part (x,y,width,height, same place in every photo), it prints how far apart their brightness is for each version. Bigger gap = easier to tell apart:

```
python lighting_test.py --images my_photos --out results --roi-black 100,80,60,60 --roi-gray 300,80,60,60
```

Open `results/<name>_sheet.jpg` to compare the versions side by side. `results/summary.csv` (with `--model`) lists what the model found in each one.

Versions: original, gray, bw (black/white), gamma, clahe, flat (light divided out), flat_clahe, retinex.
Notes: `bw` can merge black and gray, `retinex` exaggerates contrast. Judge by eye and by what the model finds, not by the gap number alone.
