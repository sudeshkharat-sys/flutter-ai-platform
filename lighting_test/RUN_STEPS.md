# Run the lighting test on your PC (Windows)

Folders (inside `lighting_test`):
- `photos`   put your real photos here (flash, shadow, good ones, black and gray parts)
- `models`   put your YOLO model here, for example `best.pt`
- `results`  made by the tool; open the `*_sheet.jpg` files here

## One time setup
Open Command Prompt and go to the folder:
```
cd path\to\flutter-ai-platform\lighting_test
```
Install the packages:
```
pip install -r requirements.txt
```

## Run 1: look at the fixes only
```
python lighting_test.py --images photos --out results
```

## Run 2: also run the model on every fix
```
python lighting_test.py --images photos --out results --model models\best.pt
```

## Run 3: also measure black vs gray gap
Boxes are x,y,width,height in pixels, one on a black part, one on a gray part:
```
python lighting_test.py --images photos --out results --model models\best.pt --roi-black 100,80,60,60 --roi-gray 300,80,60,60
```

## Read the result
- Open `results\<photo>_sheet.jpg`: all fixes side by side. Pick the one where black stays darker than gray in every photo.
- Open `results\summary.csv`: what the model found in each fix.
- Send me the sheets and the csv and I will tell you which fix to use.

## Easy way: the window (no commands)
Double click `run_ui.bat` (after the one time `pip install -r requirements.txt`).
- Open photos: pick your photos, see all light fixes side by side. Back / Next moves between photos.
- Choose model (.pt) + Run model: shows what the model finds on every fix.
- Save this sheet: saves the side by side picture.
