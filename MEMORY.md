# MEMORY

Running notes for ideas and decisions so we don't lose them. Newest at the bottom.
Add a new `##` section per idea; mark it built when done.

## Radiator scan (done, pushed)
- Model code = longest saved model code the scan starts with; everything after it = radiator traceability (VIN).
- A QR starting with no saved model code is rejected ("Invalid radiator barcode").
- Samples: `HR200L5GAA1017/11/260122:08:53`, `HR200L5GAA 416/11/260121:11:45`, `HR200L5GAA :DH045B :171126: B:51164`.
- Code: `backend/app/codegen/templates/scan_screen.dart.j2` (`_radiatorModelPrefix`).

## Label layout settings (printer)

Status: **first version written (untested - no Flutter SDK here, needs an APK rebuild).** Files: `label_layout_screen.dart.j2` (screen), `print_service.dart.j2` (`LabelRow`, saved layout, `_buildZpl` driven by rows), tile in `settings_screen.dart.j2`.

### Why
How the Zebra label prints is trial and error. Today every size is hard-coded
in `backend/app/codegen/templates/print_service.dart.j2` (`_buildZpl`), so each
tweak means a code change + rebuild. Instead: edit the label inside the app
until it looks right, then bake the final values in as the app-builder default.

### Idea
- New **Label layout** option in app **Settings**, next to the existing PC and
  Wi-Fi options / printer setup.
- Shows the label as a list of rows, starting from the current defaults
  (title, VIN, date + time, status, failed tasks, footer).
- **Add row** button: inserts a new row above/below a chosen row (e.g. above
  "DIGITAL EYE INSPECTION REPORT"); user types its text (e.g. a custom task name).
- Per row: **+ / -** buttons for text size.
- Saved on the phone (like printer DPI).

### Decisions (agreed)
1. **Live-value rows cannot be deleted** (VIN, date, time, status, failed
   tasks). They can be moved, resized or hidden. Only **custom rows** can be
   edited or deleted.
2. **Reset to default** button.
3. **VIN fit, not limit:** long values (radiator traceability such as
   `:DH045B :171126: B:51164`) shrink automatically to fit the row width; the
   chosen size is the maximum. No hard character limit that cuts text.
4. **No separate test-print button.** Not needed: do real inspections and print
   with live values to test.

### Later (ideas, not decided)
- Move up / down arrows on each row, show/hide switch, left/center alignment,
  optional line under a row.
- Copy layout between phones; or bake final layout into the app builder default
  (`generator.py` / `AppBuilder.js`) once the right sizes are known.
- Label width / length setting (code assumes 4 in = 1200 dots at 300 dpi).
- Same layout for PC / Wi-Fi printing (PC pack print path not checked yet).

### Open questions
- Where the custom task name goes (under the title vs above the status) and
  whether it is set per app, per task, or typed in the app.
- Does the PC ever print this label?
- Real sticker width (photo shows two small side-by-side labels).

## Mono photo app for glare (idea, not started)

Status: **idea only, not built.** Decided 2026-11-27.

### Why
Reflection makes inspection results bad: under light a black part can look
silver and a silver part can look black.

### Facts we agreed on
- Normal phone sensors only capture color. "Black and white" at capture is a
  gray conversion of a color photo, and even a true mono sensor does not remove
  glare (glare is light bouncing into the lens). Gray cannot be turned back into
  the real colors, but gray can always be made from color.
- So: keep the **color photo**, and use the **mono (gray) version** for the model.

### Plan
- Build a **simple app** that takes the **monochrome photo** and **saves the
  color version in the background**.
- Glare-free steps (locked exposure / ISO / white balance, diffuse light,
  polarizing filter, same angle and distance, 2-3 exposure burst, train on
  glare photos) are added **step by step later, not now**.
- Open questions: standalone app or a mode in the generated app; fixed lighting
  or not; need a sample "silver looks black" photo.

## Hide confidence % while inspecting (built, untested - no Flutter SDK here)

- New Settings switch **Show confidence % while inspecting** (default **OFF**; Settings is behind the saved password, so only a known person can turn it on).
- OFF only hides the percentage on the inspection screens (photo and live: result
  list, "PREDICTED ... %", box labels). It is **still saved** in history, local
  storage and on the server, and history still shows it.
- Code: `camera_prefs.dart.j2` (`getShowConfidence`), `settings_screen.dart.j2`
  (switch), `inspection_camera_screen.dart.j2` and
  `live_inspection_camera_screen.dart.j2` (`_showConf`),
  `detection_overlay.dart.j2` (`hideConfidence`). Needs an APK rebuild.

---

# Index of the other notes files (full detail stays in each file)

## NEXT_STEPS.md - lock / unlock inspection app
- Use case: phone in a car bonnet; Max_reg region detected, then a YOLO-cls model says locked / unlocked.
- Built: YOLO26 end-to-end decoder, classifier model kind, per-class Classify region, live decision without voting, live debug log, torch, zoom.
- Backlog (priority): 1) in-APK settings screen to tune on site, 2) detector + classifier agreement for OK, 3) vote gating (blur / steady box), 4) vibrate + beep feedback, 5) shorter timeout, 6) higher live resolution, 7) save on-site frames for retraining, 8) possible third class `unclear`.
- Also in the file: open questions, verification checklist after an APK rebuild, and updates on live decision, detection speed, letterbox, last-scan debug log, and the Task builder in the PC Runner exe (built, untested on hardware).
- Status: nothing in it was compiled or run when written.

## PERF_NOTES.md - speed discussions (not implemented unless noted)
- Manual capture feels slow (traced through `_handleCapture`).
- GPU delegate: tried, deliberately OFF, don't reopen.
- Multi-core CPU inference: not implemented, looks safe.
- OCR char-batch + CRNN sequential loop: not implemented, needs care.
- Rule: delete an entry once it is implemented and note the commit.

## LIVE_FEED_RUNNER_PLAN.md - live feed runner.py (staged)
- Why: on-device TFLite live detection can't match the Python sequence viewer (`.pt` via Ultralytics `predict()`).
- Target architecture, status of step 1 ("Runner Cam") and step 2 (model + stop-on-result, simulated only), staged build order, decisions already made, cross-repo note.

## Daily report mail / Excel changes
Files: `pc_receiver_viewer/viewer.py` (`_render_day_mail`, `_build_day_workbook`, `_add_thumbnail`), `frontend/src/components/AppBuilder.js` (task names).
1. **Photos in Excel (built, tested with fake data in LibreOffice only, NOT opened in real Excel - check on a PC):** each NOT OK row has "View photo (click + on the left)"; the [+] opens a hidden row below it with the 360 px photo (twoCell anchor so it hides with the row) and a centered text (VIN, task, detected, result, date). Closed by default; rows keep normal height. Earlier tries dropped: thumbnail in the row (row too tall), separate Photos tab (user wants it on the same page). Photos are inside the file (no link). Needs Pillow. Code: `_add_image_row` in `viewer.py`. If real Excel shows the photo over other rows when closed, fall back to a Photos tab.
2. **Green for zero (built, tested):** NOT OK = 0 gets green `#99FF99`, above 0 stays light red `#F8D7DA`. In the mail table and the Excel Summary tab. The per-app tab tables are not coloured (not asked).
3. **Image LINK in mail/Excel (idea only, NOT built - later, maybe never):** a link like `/api/image?...` needs viewer login and network access, and shows the viewer address to anyone the file is forwarded to. Decision for now: images are embedded in the Excel only, no links, no images in the mail body.
4. **Task column shows "model code - AI model name" (left as is for now, change later):** cause is `AppBuilder.js` (~lines 1279 and 1294): `taskName` falls back to `${model_code} - ${vision_project_name}` when the instruction is empty. Later fix: type an instruction for each AI model (then rebuild the APK) and/or change the fallback so it is never empty. Old rows keep the old name.
5. **Mail signature + exe (built, untested on Windows/Outlook):** footer is now a signature (Mahindra Digital Eye logo, "Digital Eye Inspection", "Automated Quality Inspection | Mahindra"; no plant name). The logo is sent inside the mail (cid), fetched from the viewer `/api/mail-logo`. `pc_receiver_viewer/build_mailer_exe.bat` builds `fetch_and_mail.exe`; settings stay in `mail_settings.json` next to it, one line per run in `fetch_and_mail.log`. To check on a PC: `--outlook-show` first.

## Export / Import app between local platform and exe (agreed idea, NOT built - do after the lighting test)
Why: the local app build sometimes crashes but the exe platform (`deploy/exe`) works, and each has its OWN database, so an app made on one does not exist on the other. Need to move an app both ways (local -> exe and exe -> local) and still get a normal in-place UPDATE on the phones, without touching the PC link, receiver or server sync.
- Signing is already the same everywhere: every generated app uses the fixed committed keystore (`app_build.gradle.j2`, `generator.py`). Identity = `package_name` + app name + `build_number` (versionCode, must go up).
- Plan: "Export app" button in the App Builder = one zip with app settings (package name, app name, build number), tasks, class rules, reference images and the model files. "Import app" on the other side creates/updates the app with the SAME identity. Build number only goes up; on a name clash it updates the existing app after a confirm.
- Existing pieces: "Duplicate" (stays in one DB), `export_router.py` (`/pc-export` pack for pc_runner, `_flutter.zip`), `AppBuilder.js` handleDownloadPcPack.
- Still to check: whether the PC link / sync settings live in the phone app or on the server. Cannot be tested here (needs both platforms and a phone).

## Lighting / black vs gray problem - "monochrome" test app (NEXT, discussed, NOT built)
Problem: flash, brightness and shadows make black parts look gray and gray parts look black, so detection confuses them.
- Goal is NOT to stay monochrome: it is to remove the lighting effect (shadow/glare) so black stays black and gray stays gray. Keep color so the existing models still work (maybe a small fine-tune).
- Methods to try: background division (blur the image to find the light, divide it out), CLAHE on the L channel (LAB), Retinex (MSR), gamma / white balance, reference patch. Also compare plain grayscale and black/white threshold (threshold may hurt: black and dark gray get merged).
- Physical side: no direct flash, diffuse light, lock exposure and white balance.
- Run it on the PC first (pc_runner already uses OpenCV before the model); phone TFLite is slower/harder.
- First step: an offline Python test tool. Input = folder of real images (including bad flash/shadow ones) + the `.pt`; output = original next to each method + model detections per method. Then, if it helps, a small separate test app, then the main app.
- Needed from the user: 5-10 sample images (some wrongly black/gray), the `.pt`, and which part is confused (is the class defined by color or by shape?).
- **Built (first version, tested only on fake-lighting images, the `--model` part not run here):** `lighting_test/lighting_test.py` (+ README, requirements). Next: run it on real photos, pick the best version, then decide on the small test app.

## Camera diag app for the phone's black-and-white sensor (Vivo X200 / V70 FE) - built, NOT compiled or run
`camera_diag/` (Flutter + Camera2 Kotlin via `native/MainActivity.kt.tpl`, build with `build_apk.bat` like camera_connector). Lists all camera ids (also hidden 0..20), physical sensors inside logical cameras, color filter (MONO?), MONOCHROME capability, effects, and takes a test photo per camera/physical sensor. Why: Vivo phones have a black-and-white sensor / pro-mode mono; the Flutter `camera` plugin cannot pick sensors and many makers hide that sensor from other apps, so test first. Written without a Flutter/Android SDK here: expect to fix build errors. If a sensor is usable, next step is native Camera2 code in the main APK; if not, use the lighting fix (`lighting_test/`).
- **Result of camera_diag (2026-12-02): no black-and-white sensor is usable by apps on either phone.** V70 FE: only camera 0 (back) and 1 (front), both color (GBRG/GRBG), no logical multi-camera. X200: logical back camera 0 with physical sensors 2 (main), 3 (tele), 4 (ultrawide), all color (BGGR/GRBG), plus hidden camera 5 (1920x1080, focal 0.0, BGGR, no RAW; not checked with a test photo). No MONOCHROME capability anywhere; pro-mode mono is the maker's own software. Both phones have MANUAL_SENSOR (exposure lock) and RAW on the main back sensor(s). Decision: use the lighting fix (`lighting_test/`) + locked exposure/white balance and no flash; native sensor selection only if needed (X200 only).

## MAI POC Camera app (`mai_poc_camera/`) - built, NOT compiled or run (no Flutter SDK here)
Purpose: make picture datasets. On open: pick a folder or create one (inside `/storage/emulated/0/MAI_POC_Camera/`), then every picture is saved only in that folder as `<folder>_<date>_<time>.jpg`. Red camera icon (`tools/make_icon.py`, icons already generated in `icons/`). Camera screen: shutter, flash OFF by default, lock exposure+focus, undo last picture. Needs "All files access" on Android 11+ (permission_handler). Build like camera_diag: `build_apk.bat` (runs `setup_android.py`: flutter create, permissions, name, icon). Ideas not built yet: zip+share, red guide box like the inspection app, upload to the platform as a dataset.
