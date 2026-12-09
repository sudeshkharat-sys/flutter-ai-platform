# Flat filter: Python vs Dart

`make_flat()` in `lighting_test.py` (OpenCV) is the reference. The Dart code (`flatFilterExact`, in
`mai_poc_camera/lib/flat_filter.dart` and at the end of `detector.dart.j2`) does the same steps:
LAB (8 bit) -> blur L with sigma = longest side / 6 -> L / light * mean(light) -> LAB back with the original a, b.

`flat_dart_check.py` is the same algorithm written with plain loops/lookup tables (the way the Dart does it)
and compares it with `make_flat()`. Run: `python flat_dart_check.py`.

Result (1600 px photos): mean difference 0.15 - 0.35 of 255, a few pixels differ by up to 6 (rounding of OpenCV's
8-bit LAB tables). Not bit-for-bit identical, but the same picture to the eye and to the model.

Not compiled in Dart yet: build the APK and compare one photo with the lighting test window.
In the inspection app the picture is made at most 1024 px on the long side before the filter (the model uses 640 anyway);
the photo app flattens the full size picture.

## Compare the phone with the PC on the SAME photo (3 pictures)
1. PC: open the photo in the lighting test window (`run_ui.bat`), pick the fix (for example `flat`), click **Save original + this fix**.
   It saves `<name>_original.jpg` (the file unchanged) and `<name>_flat.jpg` (made from the FULL size photo, JPEG quality 92 like the phone).
2. Copy `<name>_original.jpg` to the phone. In MAI POC Camera open the folder (eye icon) -> **BETA** -> **Upload photo** -> **Flat**.
   The app saves `<folder>_<time>_up.jpg` and `<folder>_<time>_up_flat.jpg`. Copy `..._up_flat.jpg` back to the PC.
3. Run: `python compare_three.py <name>_original.jpg <name>_flat.jpg <folder>_<time>_up_flat.jpg`
   It prints sizes, brightness, how far each file is from the fix made again here, and a table of WHERE (which part of the picture)
   the phone is brighter or darker. It saves `compare_out/sheet.jpg` (original | PC | phone | difference).
