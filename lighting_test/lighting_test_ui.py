"""
lighting_test_ui.py -- window to test which light fix helps the model.   Start: run_ui.bat

Steps in the window
 1. Choose model  : your .pt or the .tflite the phone app uses (best = the same .tflite as the app).
 2. Open photos   : pick photos. The correct class of each photo is taken from its FOLDER NAME
                    (folder "black" -> expected class "black"), or type it in the box
                    "Expected class" to use one class for all photos.
 3. Run test      : runs the model on the original and on every light fix and counts how many
                    photos the model got right.
 4. Look at photos: pick a photo in the list and a version in the "Show" box.
"""

import os
import queue
import threading
import base64
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import cv2

from lighting_test import METHODS, MAKERS

MAX_SIDE = 1280          # big photos are shrunk first so the window cannot run out of memory
VIEW_W, VIEW_H = 900, 600


def shrink(img):
    h, w = img.shape[:2]
    big = max(h, w)
    if big > MAX_SIDE:
        s = MAX_SIDE / big
        img = cv2.resize(img, (int(w * s), int(h * s)))
    return img


def fit_to_view(img):
    h, w = img.shape[:2]
    s = min(VIEW_W / w, VIEW_H / h)
    return cv2.resize(img, (max(1, int(w * s)), max(1, int(h * s))))


def to_tk(img):
    ok, png = cv2.imencode(".png", img)
    return tk.PhotoImage(data=base64.b64encode(png.tobytes()))


class App:
    def __init__(self, root):
        self.root = root
        root.title("Lighting test - black vs gray")
        self.model_path = ""
        self.model = None
        self.photos = []          # list of dicts: path, expected, versions, results
        self.messages = queue.Queue()
        self.image_ref = None

        top = tk.Frame(root)
        top.pack(fill="x", padx=8, pady=6)
        tk.Button(top, text="1. Choose model", command=self.choose_model).pack(side="left")
        tk.Button(top, text="2. Open photos", command=self.open_photos).pack(side="left", padx=6)
        tk.Label(top, text="Expected class:").pack(side="left", padx=(12, 2))
        self.expected_box = tk.Entry(top, width=14)
        self.expected_box.pack(side="left")
        tk.Label(top, text="(empty = folder name)").pack(side="left", padx=4)
        self.run_button = tk.Button(top, text="3. Run test", command=self.run_test)
        self.run_button.pack(side="left", padx=12)

        self.status = tk.Label(root, text="Choose a model and open photos", anchor="w")
        self.status.pack(fill="x", padx=8)

        body = tk.Frame(root)
        body.pack(fill="both", expand=True, padx=8, pady=6)

        left = tk.Frame(body)
        left.pack(side="left", fill="y")
        tk.Label(left, text="Score (photos correct)").pack(anchor="w")
        self.score_tree = ttk.Treeview(left, columns=("right", "wrong", "none"), height=9)
        self.score_tree.heading("#0", text="Fix")
        self.score_tree.heading("right", text="Right")
        self.score_tree.heading("wrong", text="Wrong")
        self.score_tree.heading("none", text="Not found")
        self.score_tree.column("#0", width=110)
        for c in ("right", "wrong", "none"):
            self.score_tree.column(c, width=70, anchor="center")
        self.score_tree.pack(fill="x")

        tk.Label(left, text="Photos (click one)").pack(anchor="w", pady=(10, 0))
        self.photo_list = tk.Listbox(left, width=48, height=14, exportselection=False)
        self.photo_list.pack(fill="both", expand=True)
        self.photo_list.bind("<<ListboxSelect>>", lambda e: self.show_selected())

        right = tk.Frame(body)
        right.pack(side="left", fill="both", expand=True, padx=(10, 0))
        pick = tk.Frame(right)
        pick.pack(fill="x")
        tk.Label(pick, text="Show:").pack(side="left")
        self.version_var = tk.StringVar(value="original")
        self.version_box = ttk.Combobox(pick, textvariable=self.version_var, values=METHODS,
                                        state="readonly", width=14)
        self.version_box.pack(side="left", padx=4)
        self.version_box.bind("<<ComboboxSelected>>", lambda e: self.show_selected())
        self.info = tk.Label(right, text="", anchor="w", justify="left", wraplength=900)
        self.info.pack(fill="x", pady=4)
        self.image_label = tk.Label(right)
        self.image_label.pack()

        root.after(200, self.check_messages)

    # ----- buttons -----
    def choose_model(self):
        path = filedialog.askopenfilename(title="Choose model", filetypes=[("Model", "*.pt *.tflite")])
        if path:
            self.model_path = path
            self.model = None
            self.status.config(text="Model: " + os.path.basename(path))

    def open_photos(self):
        paths = filedialog.askopenfilenames(
            title="Pick photos", filetypes=[("Images", "*.jpg *.jpeg *.png *.bmp")])
        if not paths:
            return
        typed = self.expected_box.get().strip()
        self.photos = []
        self.photo_list.delete(0, "end")
        for p in paths:
            expected = typed or os.path.basename(os.path.dirname(p))
            self.photos.append({"path": p, "expected": expected, "versions": None, "results": {}})
            self.photo_list.insert("end", f"{os.path.basename(p)}   (expected: {expected})")
        self.status.config(text=f"{len(self.photos)} photos loaded")
        self.photo_list.selection_set(0)
        self.show_selected()

    def run_test(self):
        if not self.photos:
            messagebox.showinfo("Photos", "Open photos first")
            return
        if not self.model_path:
            messagebox.showinfo("Model", "Choose a model first")
            return
        self.run_button.config(state="disabled")
        threading.Thread(target=self.work, daemon=True).start()

    # ----- background work (so the window never freezes) -----
    def work(self):
        try:
            if self.model is None:
                self.messages.put(("status", "Loading model..."))
                from ultralytics import YOLO
                self.model = YOLO(self.model_path)
            scores = {m: [0, 0, 0] for m in METHODS}     # right, wrong, not found
            for i, photo in enumerate(self.photos):
                self.messages.put(("status", f"Testing photo {i + 1} of {len(self.photos)}..."))
                img = cv2.imread(photo["path"])
                if img is None:
                    continue
                img = shrink(img)
                photo["versions"] = {}
                photo["results"] = {}
                for method in METHODS:
                    version = MAKERS[method](img)
                    result = self.model(version, conf=0.5, verbose=False)[0]
                    found = [result.names[int(b.cls)] for b in result.boxes]
                    photo["versions"][method] = result.plot()
                    photo["results"][method] = found
                    expected = photo["expected"].lower()
                    names = [f.lower() for f in found]
                    if expected in names:
                        scores[method][0] += 1
                    elif names:
                        scores[method][1] += 1
                    else:
                        scores[method][2] += 1
            self.messages.put(("done", scores))
        except Exception as e:
            self.messages.put(("error", str(e)))

    def check_messages(self):
        try:
            while True:
                kind, data = self.messages.get_nowait()
                if kind == "status":
                    self.status.config(text=data)
                elif kind == "error":
                    self.status.config(text="Error")
                    self.run_button.config(state="normal")
                    messagebox.showerror("Error", data)
                elif kind == "done":
                    self.run_button.config(state="normal")
                    self.fill_scores(data)
                    self.status.config(text="Done. Pick a photo and a version to look at.")
                    self.show_selected()
        except queue.Empty:
            pass
        self.root.after(200, self.check_messages)

    def fill_scores(self, scores):
        for row in self.score_tree.get_children():
            self.score_tree.delete(row)
        total = len(self.photos)
        for method in METHODS:
            right, wrong, none = scores[method]
            self.score_tree.insert("", "end", text=method, values=(f"{right}/{total}", wrong, none))

    # ----- show one photo / one version -----
    def show_selected(self):
        sel = self.photo_list.curselection()
        if not sel:
            return
        photo = self.photos[sel[0]]
        method = self.version_var.get()
        if photo["versions"] is not None:
            img = photo["versions"][method]
            found = ", ".join(photo["results"][method]) or "nothing"
            self.info.config(text=f"{method}: model found {found}   |   expected: {photo['expected']}")
        else:
            img = cv2.imread(photo["path"])
            if img is None:
                return
            img = MAKERS[method](shrink(img))
            self.info.config(text=f"{method} (model not run yet)   |   expected: {photo['expected']}")
        self.image_ref = to_tk(fit_to_view(img))
        self.image_label.config(image=self.image_ref)


if __name__ == "__main__":
    root = tk.Tk()
    root.geometry("1300x760")
    App(root)
    root.mainloop()
