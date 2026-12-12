# MAI POC Camera

Small app to make a picture dataset. Red camera icon.

1. Open the app. Pick a folder, or tap **New folder** and type a name (example `black_part`).
2. The camera opens. Tap the red button for one picture, or **hold it** for fast continuous pictures (lift your finger to stop). Pictures are saved **only in that folder**.
3. On the folder list, the **eye icon** opens the pictures of that folder inside the app: tap = big view (swipe, bin deletes for good), long press = select many and delete.
4. Go back (arrow) to pick another folder.

Pictures are saved in `/storage/emulated/0/MAI_POC_Camera/<folder>/` on the phone, named
`<folder>_<date>_<time>.jpg`. Copy them to the PC with a USB cable (File Transfer mode) or any file manager.

Buttons on the camera screen
- lock icon (top): locks exposure and focus, so all pictures are lit the same way
- filter strip (bottom, above the red button): **normal** or one of the 8 new light fixes, in two groups picked by the two buttons above the strip: **New fixes (colour)** and **New fixes (black & white)**. Fixes: `sk_clahe`, `rolling_ball`, `homomorphic`, `flash_fix`, `shadow_lift`, `light_balance`, `flat_edge`, `gray_world`. The black & white group has the same 8, named `<fix>_bw`: the fix first, then turned into a gray picture (monochrome). With a fix, each picture also saves `<name>_<fix>.jpg` (or `_<fix>_bw.jpg`). The original stays. They are hand-written Dart versions of `lighting_test/more_filters.py` (no OpenCV / scikit-image on the phone): close to the PC result, not identical (`sk_clahe` and `rolling_ball` differ most). The earlier filters (`flat`, `gamma`, `clahe`, `retinex`, gray, bw, ...) are hidden on the phone for now but still in `light_filters.dart`.
- flash icon (top): flash is OFF by default (flash is what makes black look gray)
- undo icon (bottom left): deletes the last picture you took

BETA button (top right of the picture screen, the eye icon)
- **Upload photo**: pick photos from the phone (any photo, for example one taken by another camera). Choose **Normal** (the original
  is only copied into the folder, byte for byte, named `<folder>_<time>_up.jpg`) or one of the 8 new fixes (colour or black & white), or **ALL 8 (colour)**, **ALL 8 (black & white)**, or **EVERYTHING** (16 copies, one `<folder>_<time>_up_<fix>.jpg` per fix, to compare; for example `_up_light_balance.jpg`,
  made by the same filter as the camera). Use it to run the SAME photo through the phone filter and the PC `lighting_test` window, then
  compare the two results with `lighting_test/compare_three.py`.

First start: the app asks for "All files access" (Android 11 and newer). Switch it on and come back.

Build (Windows, same as camera_diag / camera_connector): double-click `build_apk.bat`, install
`build\app\outputs\flutter-apk\app-release.apk` on the phone.

Status: `flutter analyze lib` is clean (only a deprecation notice). Built into an APK on a PC once: the first build failed on a manifest conflict (fixed in setup_android.py). Not tested on a phone yet.
Change the icon: `python tools/make_icon.py` (needs `pip install pillow`).
