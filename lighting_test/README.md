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

## More light fixes + fake flash / shadow test

`more_filters.py` adds: `sk_clahe`, `rolling_ball` (scikit-image), `homomorphic`, `flash_fix`, `shadow_lift`, `light_balance`, `flat_edge`, `gray_world`.
They appear in `lighting_test.py` automatically (sheet, gap table, model test). Install once: `pip install -r requirements.txt`.

`score_filters.py` tests every fix with fake problems on a CLEAN photo: a glare patch on the black part (flash: black looks gray)
and a dark patch on the gray part (shadow: gray looks black), then prints the black/gray gap per fix:

```
python score_filters.py --images clean_photos --roi-black 100,80,60,60 --roi-gray 300,80,60,60
python score_filters.py --images clean_photos --roi-black 100,80,60,60 --roi-gray 300,80,60,60 --albu
```

`--albu` also makes random albumentations shadow / sun-flare versions in `score_out/fake` to run the model on
(`python lighting_test.py --images score_out/fake --model best.pt`). The fake effects are a rough guide only: confirm on real photos.

## Two groups: colour kept / black & white
So the two kinds are never mixed up when you check by eye:
- **Colour kept**: the fix changes the light but the colours stay (gamma, clahe, flat, flat_clahe, retinex + all the extra fixes in `more_filters.py`).
- **Black & white (monochrome)**: gray, bw, red_ch, green_ch, blue_ch, value, lightness, gray_flat, gray_clahe, gray_flat_clahe, stretch, edges.

Command line: `python lighting_test.py --images my_photos --out results --group colour` (or `bw`, default `all`).
Window (`run_ui.bat`): pick **Group** (All / Colour kept / Black & white) next to Strength.
Phone (MAI POC Camera): the camera strip has two buttons, **Colour kept** and **Black & white**, and the filters of that group; Upload photo lists the two groups with an "ALL" option for each (and EVERYTHING).
