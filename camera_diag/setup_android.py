"""
Prepares the camera diagnostic app for building: generates android/ if missing, installs the
native camera code (native/*.kt.tpl), the camera permission and minSdk 24. Safe to run repeatedly.

    python setup_android.py            # then: flutter build apk --release
"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)

MARK = "camera-diag-setup"


def read(p):
    with open(p, encoding="utf-8") as f:
        return f.read()


def write(p, s):
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(s)


def main():
    if not os.path.isdir("android"):
        print("android/ missing -> flutter create ...")
        r = subprocess.run("flutter create --project-name camera_diag --org com.example --platforms android .", shell=True)
        if r.returncode != 0:
            sys.exit("flutter create failed (is Flutter on PATH? run: flutter doctor)")

    gradle = next((n for n in ("android/app/build.gradle.kts", "android/app/build.gradle") if os.path.exists(n)), None)
    if not gradle:
        sys.exit("android/app/build.gradle(.kts) not found -- did flutter create fail?")
    g = read(gradle)
    m = re.search(r'namespace\s*=?\s*"([\w.]+)"', g) or re.search(r'applicationId\s*=?\s*"([\w.]+)"', g)
    package = m.group(1) if m else "com.example.camera_diag"
    print("package:", package)

    # Kotlin source
    kdir = os.path.join("android", "app", "src", "main", "kotlin", *package.split("."))
    os.makedirs(kdir, exist_ok=True)
    jdir = os.path.join("android", "app", "src", "main", "java", *package.split("."))
    stale = os.path.join(jdir, "MainActivity.java")
    if os.path.exists(stale):
        os.remove(stale)
    for f in sorted(os.listdir("native")):
        if f.endswith(".kt.tpl"):
            write(os.path.join(kdir, f[:-4]), read(os.path.join("native", f)).replace("__PACKAGE__", package))
            print("installed", f[:-4])

    # manifest: camera permission + a readable name
    mpath = "android/app/src/main/AndroidManifest.xml"
    x = read(mpath)
    if MARK not in x:
        x = x.replace("<application", f'    <!-- {MARK} -->\n    <uses-permission android:name="android.permission.CAMERA"/>\n    <application', 1)
        x = re.sub(r'android:label="[^"]*"', 'android:label="Camera Diag"', x, count=1)
        write(mpath, x)
        print("manifest patched")

    # gradle: minSdk 24
    kts = gradle.endswith(".kts")
    g = re.sub(r"minSdk(Version)?\s*=?\s*(flutter\.minSdkVersion|\d+)",
               "minSdk = 24" if kts else "minSdkVersion 24", g, count=1)
    write(gradle, g)
    print("\nSetup done. Next: flutter pub get && flutter build apk --release")


if __name__ == "__main__":
    main()
