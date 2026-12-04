"""
Prepares MAI POC Camera for building: generates android/ if missing, then sets the permissions,
the app name, minSdk 24 and the red camera icon. Safe to run repeatedly.

    python setup_android.py            # then: flutter build apk --release
"""
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)

MARK = "mai-poc-camera-setup"


def read(p):
    with open(p, encoding="utf-8") as f:
        return f.read()


def write(p, s):
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(s)


def main():
    if not os.path.isdir("android"):
        print("android/ missing -> flutter create ...")
        r = subprocess.run("flutter create --project-name mai_poc_camera --org com.mai --platforms android .", shell=True)
        if r.returncode != 0:
            sys.exit("flutter create failed (is Flutter on PATH? run: flutter doctor)")

    gradle = next((n for n in ("android/app/build.gradle.kts", "android/app/build.gradle") if os.path.exists(n)), None)
    if not gradle:
        sys.exit("android/app/build.gradle(.kts) not found -- did flutter create fail?")

    # manifest: permissions + app name
    mpath = "android/app/src/main/AndroidManifest.xml"
    x = read(mpath)
    if MARK not in x:
        perms = (
            f'    <!-- {MARK} -->\n'
            '    <uses-permission android:name="android.permission.CAMERA"/>\n'
            '    <uses-permission android:name="android.permission.READ_EXTERNAL_STORAGE" android:maxSdkVersion="32"/>\n'
            '    <uses-permission android:name="android.permission.WRITE_EXTERNAL_STORAGE" android:maxSdkVersion="32"/>\n'
            '    <uses-permission android:name="android.permission.MANAGE_EXTERNAL_STORAGE"/>\n'
        )
        x = x.replace("<application", perms + "    <application", 1)
        x = re.sub(r'android:label="[^"]*"', 'android:label="MAI POC Camera"', x, count=1)
        write(mpath, x)
        print("manifest patched")

    # The camera plugin also declares the storage permissions with a different maxSdkVersion.
    # "tools:replace" tells Android to use OUR value (otherwise: "Manifest merger failed").
    x = read(mpath)
    if 'xmlns:tools=' not in x:
        x = x.replace("<manifest ", '<manifest xmlns:tools="http://schemas.android.com/tools" ', 1)
    for perm in ("READ_EXTERNAL_STORAGE", "WRITE_EXTERNAL_STORAGE"):
        pattern = r'(<uses-permission android:name="android\.permission\.%s")(?![^>]*tools:replace)' % perm
        x = re.sub(pattern, r'\1 tools:replace="android:maxSdkVersion"', x, count=1)
    write(mpath, x)

    # gradle: minSdk 24
    g = read(gradle)
    kts = gradle.endswith(".kts")
    g = re.sub(r"minSdk(Version)?\s*=?\s*(flutter\.minSdkVersion|\d+)",
               "minSdk = 24" if kts else "minSdkVersion 24", g, count=1)
    write(gradle, g)

    # red camera icon
    for folder in sorted(os.listdir("icons")):
        src = os.path.join("icons", folder, "ic_launcher.png")
        if os.path.exists(src):
            dest_dir = os.path.join("android", "app", "src", "main", "res", folder)
            os.makedirs(dest_dir, exist_ok=True)
            shutil.copyfile(src, os.path.join(dest_dir, "ic_launcher.png"))
    print("icons installed")
    print("\nSetup done. Next: flutter pub get && flutter build apk --release")


if __name__ == "__main__":
    main()
