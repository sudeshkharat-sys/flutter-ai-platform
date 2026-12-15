# APK tester platform

Run the same steps as the phone app on a photo, on your laptop, with the full log.
Use it to find out WHY the detector or the classifier is wrong, without building an APK each time.

## Start (Windows)
Double-click `run.bat` (first time it installs what it needs), or in PowerShell:

    pip install -r requirements.txt
    python app.py

Then open http://localhost:5055

## Use (easiest): load the build
1. Step 1: upload the built `.apk` (or the exported project `.zip` / folder). The tester takes out the
   models, labels and every task's settings (thresholds, crop margin, pass label, classes, light filter).
2. Pick the task. Everything is filled in by itself (you can still change any value in step 2).
3. Step 3: choose a photo and press **Analyse photo**. There is no VIN scan step here.
New builds also carry `assets/tester_config.json` (detector threshold, classifier). An old APK still loads;
the threshold is then assumed to be 0.5.

## Use (manual): paths
1. Fill the paths once (they are remembered in `settings.json`):
   - Detector `.tflite`: the `model_N.tflite` from the exported app folder (`assets\models`).
     Labels are read from `labels_N.txt` next to it.
   - Classifier `.tflite` (the other `model_N.tflite`) and, to compare, the classifier `.pt`.
2. Set the light filter, thresholds, crop margin, classified class (e.g. `CAP`) and the pass label.
3. Choose a photo and press **Analyse photo**.

## What you see
- BEFORE (no filter) and AFTER (light filter) side by side, with boxes and percentages.
- For every classified region: the exact crop the classifier got and the percentage of EVERY label.
- A table of crop margins (from the original and from the filtered photo): shows if the answer
  changes when the crop changes.
- The `.pt` answer on the same crop: if `.pt` is right and `.tflite` is wrong, the conversion is the problem.
- The full log, in the same style as the app's debug log.

## Steps copied from the app
filter (shrink to 1024, filter, JPEG 92) -> detector input stretched to model size, RGB 0..1 ->
boxes + NMS (0.45 same class, 0.85 other class) -> classifier on the best box of each classified class,
cut from the ORIGINAL photo with the margin -> shorter side to model size, centre crop, RGB 0..1.

Small differences to the phone are possible (resize code is not byte for byte the same, the filters are
the `lighting_test` Python versions). Boxes and percentages should be very close.
Not supported: end-to-end detector exports ([1, N, 6]) and `_bw` filter names.
