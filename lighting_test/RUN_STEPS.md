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
1. Choose model: your `.pt`, or the `.tflite` the phone uses (best, same as the app). A .tflite also needs `pip install tensorflow`.
2. Open photos: the correct class comes from the FOLDER NAME (folder `black` = expected `black`), or type it in "Expected class".
3. Run test: the table shows how many photos the model got right with each light fix.
4. Click a photo and pick a version in "Show" to look at it (one big picture, fits the window).

Download the .tflite + labels from the platform: Models page > "Download TFLite" (a zip).
