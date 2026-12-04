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
- Open photos: pick photos from anywhere. Nothing is copied or saved.
- Load model (optional): a .tflite (same as the phone app, also needs `pip install tensorflow`) or a .pt. Its class names fill the "Expected class" box. No model? Everything still works except "Check with model".
- Strength slider: 0 = original, 100 = full fix.
- Tab "Original vs Fix": original left, chosen fix right, a sideways row of all fixes below (click one).
- Tab "Compare 2 photos": pick two photos. The list says for every fix if the two photos look more different (BETTER), the same, or less different (WORSE). A red box marks the part compared (drag a new one if needed).
- Tab "All fixes": every fix of one photo on one scrollable screen.

Download the .tflite + labels from the platform: Models page > "Download TFLite" (a zip).
