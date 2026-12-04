"""
Makes the red camera launcher icons (white background, red camera) into icons/mipmap-*/ic_launcher.png.
Needs Pillow:  pip install pillow      Run:  python tools/make_icon.py
The finished icons are already in the repo, so you only run this to change the look.
"""
import os

from PIL import Image, ImageDraw

RED = (220, 20, 60, 255)
WHITE = (255, 255, 255, 255)
SIZES = {"mipmap-mdpi": 48, "mipmap-hdpi": 72, "mipmap-xhdpi": 96, "mipmap-xxhdpi": 144, "mipmap-xxxhdpi": 192}
HERE = os.path.dirname(os.path.abspath(__file__))


def draw_icon(size):
    big = 1024
    img = Image.new("RGBA", (big, big), WHITE)
    d = ImageDraw.Draw(img)
    # camera body
    d.rounded_rectangle((150, 330, 874, 800), radius=90, fill=RED)
    # top bump (viewfinder)
    d.rounded_rectangle((340, 230, 580, 360), radius=40, fill=RED)
    # lens: white ring, red inside, white highlight
    d.ellipse((512 - 190, 565 - 190, 512 + 190, 565 + 190), fill=WHITE)
    d.ellipse((512 - 140, 565 - 140, 512 + 140, 565 + 140), fill=RED)
    d.ellipse((512 - 70, 565 - 70, 512 + 70, 565 + 70), fill=WHITE)
    d.ellipse((512 - 35, 565 - 35, 512 + 35, 565 + 35), fill=RED)
    # small flash dot
    d.ellipse((740, 385, 820, 465), fill=WHITE)
    return img.resize((size, size), Image.LANCZOS)


for folder, size in SIZES.items():
    out = os.path.join(HERE, "..", "icons", folder)
    os.makedirs(out, exist_ok=True)
    draw_icon(size).save(os.path.join(out, "ic_launcher.png"))
    print("saved", folder, size)
