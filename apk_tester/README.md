# APK tester platform

Run the same steps as the phone app on a photo, on your laptop, with the full log.
Use it to find out WHY the detector or the classifier is wrong, without building an APK each time.

## Start (Windows)
Double-click `run.bat` (first time it installs what it needs), or in PowerShell:

    pip install -r requirements.txt
    python app.py

Then open http://localhost:5055

## Three ways to get a build into the tester
1. **Download Tester Pack** (dashboard, app page): a zip with this tester AND the app's models and settings.
   Unzip, double-click `run.bat`: the build opens by itself. No APK needed.
2. **The downloaded APK** ("Download Ready APK"): upload it in step 1 on the page.
3. **The exported project folder** on the build PC (`backend\data\exports\<id>\<project>`): paste its path in step 1.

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

## Models it can test
| Model in the build | Supported |
|---|---|
| Detector | yes (stretch, or letterbox when the build has OCR, like the app) |
| Segmentation | yes: outline polygons are drawn (same mask steps as the app) |
| Classifier | yes: every label's percentage, crop, margin table, optional `.pt` compare |
| OCR CRNN (whole text line + CTC) | yes, shows the picture the model saw |
| OCR CNN (one character at a time, optional char-only detector) | yes, per-character result |
| Whole-word model | yes, top 2 words with percentages |
| Google ML Kit OCR | NO: it only exists on the phone. Classes using it are listed with a note |

The models are told apart by their shapes, so the file names do not matter. Per-class OCR settings
(engine, target text, exact/contains) come from the build's `models_manifest.json` and fill the
"OCR per class" box, which you can edit.

Small differences to the phone are possible (resize code is not byte for byte the same, the filters are
the `lighting_test` Python versions). Boxes and percentages should be very close.
Not supported: end-to-end detector exports ([1, N, 6]), `_bw` filter names and ML Kit.
The OCR picture steps (histogram equalize, CLAHE, polarity, dot fusion) are copies of the Dart code, but the
resize code differs slightly, so an OCR read can differ from the phone on a borderline picture.
