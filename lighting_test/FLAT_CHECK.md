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
