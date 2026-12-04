# MAI POC Camera

Small app to make a picture dataset. Red camera icon.

1. Open the app. Pick a folder, or tap **New folder** and type a name (example `black_part`).
2. The camera opens. Tap the red button: the picture is saved **only in that folder**.
3. Go back (arrow) to pick another folder.

Pictures are saved in `/storage/emulated/0/MAI_POC_Camera/<folder>/` on the phone, named
`<folder>_<date>_<time>.jpg`. Copy them to the PC with a USB cable (File Transfer mode) or any file manager.

Buttons on the camera screen
- lock icon (top): locks exposure and focus, so all pictures are lit the same way
- flash icon (top): flash is OFF by default (flash is what makes black look gray)
- undo icon (bottom left): deletes the last picture you took

First start: the app asks for "All files access" (Android 11 and newer). Switch it on and come back.

Build (Windows, same as camera_diag / camera_connector): double-click `build_apk.bat`, install
`build\app\outputs\flutter-apk\app-release.apk` on the phone.

Status: written without a Flutter SDK here, NOT compiled or run yet. Expect to fix build errors.
Change the icon: `python tools/make_icon.py` (needs `pip install pillow`).
