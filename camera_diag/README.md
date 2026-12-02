# Camera Diag

Small test app: lists every camera and sensor Android shows to an app (also tries hidden ids), says
which ones report a black-and-white (MONO) sensor, and takes a test photo from each camera or from each
physical sensor inside a camera. Purpose: find out if the phone's black-and-white sensor can be used by our apps.

Build (Windows, same as camera_connector): double-click `build_apk.bat`, install
`build\app\outputs\flutter-apk\app-release.apk` on the phone.

On the phone: press **Scan cameras**, then **Test photo** on each camera / sensor, then **Copy report**
and send the text plus a screenshot of the photos you got.
A green card = that camera says it is monochrome.
