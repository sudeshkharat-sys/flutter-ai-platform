"""
lighting_test_ui.py -- simple window for the lighting test. Double click run_ui.bat (or: python lighting_test_ui.py)

1. Click "Open photos" and pick one or more photos.
2. You see the photo with every light fix side by side (Next / Back to move between photos).
3. Optional: click "Choose model" (best.pt) and tick "Run model" to see what the model finds on each fix.
4. "Save this sheet" saves the side by side picture.
"""

import base64
import os
import tkinter as tk
from tkinter import filedialog, messagebox

import cv2

from lighting_test import METHODS, MAKERS, make_sheet, run_model

TILE_WIDTH = 330


def to_photo_image(img_bgr):
    # tkinter can show a PNG without extra packages
    ok, png = cv2.imencode(".png", img_bgr)
    return tk.PhotoImage(data=base64.b64encode(png.tobytes()))


class App:
    def __init__(self, root):
        self.root = root
        root.title("Lighting test - black vs gray")
        self.files = []
        self.index = 0
        self.model_path = ""
        self.model = None
        self.run_model_var = tk.BooleanVar(value=False)
        self.sheet = None
        self.photo_ref = None

        top = tk.Frame(root)
        top.pack(fill="x", padx=8, pady=6)
        tk.Button(top, text="Open photos", command=self.open_photos).pack(side="left")
        tk.Button(top, text="Choose model (.pt)", command=self.choose_model).pack(side="left", padx=6)
        tk.Checkbutton(top, text="Run model", variable=self.run_model_var, command=self.show).pack(side="left")
        tk.Button(top, text="Back", command=lambda: self.move(-1)).pack(side="left", padx=(20, 2))
        tk.Button(top, text="Next", command=lambda: self.move(1)).pack(side="left")
        tk.Button(top, text="Save this sheet", command=self.save_sheet).pack(side="left", padx=20)

        self.status = tk.Label(root, text="Click 'Open photos' to start", anchor="w")
        self.status.pack(fill="x", padx=8)
        self.canvas_label = tk.Label(root)
        self.canvas_label.pack(padx=8, pady=6)

    def open_photos(self):
        paths = filedialog.askopenfilenames(
            title="Pick photos", filetypes=[("Images", "*.jpg *.jpeg *.png *.bmp")])
        if not paths:
            return
        self.files = list(paths)
        self.index = 0
        self.show()

    def choose_model(self):
        path = filedialog.askopenfilename(title="Pick YOLO model", filetypes=[("Model", "*.pt")])
        if path:
            self.model_path = path
            self.model = None
            self.run_model_var.set(True)
            self.show()

    def move(self, step):
        if self.files:
            self.index = (self.index + step) % len(self.files)
            self.show()

    def show(self):
        if not self.files:
            return
        path = self.files[self.index]
        img = cv2.imread(path)
        if img is None:
            messagebox.showerror("Error", "Cannot read " + path)
            return
        use_model = self.run_model_var.get() and self.model_path
        if use_model and self.model is None:
            self.status.config(text="Loading model, please wait...")
            self.root.update()
            try:
                from ultralytics import YOLO
                self.model = YOLO(self.model_path)
            except Exception as e:
                messagebox.showerror("Model error", str(e))
                self.run_model_var.set(False)
                use_model = False
        self.status.config(text="Working...")
        self.root.update()
        items = []
        lines = []
        for method in METHODS:
            version = MAKERS[method](img)
            if use_model and self.model is not None:
                version, found, count = run_model(self.model, version, 0.5)
                lines.append(f"{method}: {count} found {found}")
            items.append((method, version))
        self.sheet = make_sheet(items, columns=4, tile_width=TILE_WIDTH)
        self.photo_ref = to_photo_image(self.sheet)
        self.canvas_label.config(image=self.photo_ref)
        text = f"{self.index + 1}/{len(self.files)}  {os.path.basename(path)}"
        if lines:
            text += "   |   " + "  |  ".join(lines)
        self.status.config(text=text, wraplength=1300, justify="left")

    def save_sheet(self):
        if self.sheet is None:
            return
        name = os.path.splitext(os.path.basename(self.files[self.index]))[0] + "_sheet.jpg"
        path = filedialog.asksaveasfilename(initialfile=name, defaultextension=".jpg")
        if path:
            cv2.imwrite(path, self.sheet)
            messagebox.showinfo("Saved", path)


if __name__ == "__main__":
    root = tk.Tk()
    App(root)
    root.mainloop()
