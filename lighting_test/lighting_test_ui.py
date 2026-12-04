"""
lighting_test_ui.py -- window to test light fixes on photos.   Start: run_ui.bat

The model is OPTIONAL. Without a model you can still compare photos and measure brightness.

Top bar
    Open photos   : pick photos (you can pick many).
    Load model    : optional, a .tflite (same as the phone app) or .pt. Its class names fill the
                    "Expected class" box. "Labels file" is only needed if the class names are empty.
    Strength      : 0 = original, 100 = full fix.

Tab 1  Original vs Fix : original on the left, the chosen fix on the right.
                         Under them a row of all fixes - slide it sideways and click one.
Tab 2  Black vs Gray   : pick a black photo and a gray photo, drag a box on a part of each original.
                         The table shows, for every fix, how far apart black and gray are.
                         BIGGER gap = easier to tell apart. Look at the 4 pictures to confirm.
Tab 3  All fixes       : every fix of the photo on one scrollable screen.
"""

import base64
import os
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import cv2

from lighting_test import METHODS, MAKERS, make_sheet

MAX_SIDE = 1000          # big photos are shrunk first so the window cannot run out of memory
BIG = (520, 400)         # size of the two big pictures (tab 1)
SMALL = (285, 230)       # size of the four pictures (tab 2)
THUMB = 150              # width of a picture in the row of fixes
DEFAULT_BOX = (0.3, 0.3, 0.7, 0.7)


def shrink(img):
    h, w = img.shape[:2]
    big = max(h, w)
    if big > MAX_SIDE:
        s = MAX_SIDE / big
        img = cv2.resize(img, (int(w * s), int(h * s)))
    return img


def fit(img, box):
    h, w = img.shape[:2]
    s = min(box[0] / w, box[1] / h)
    return cv2.resize(img, (max(1, int(w * s)), max(1, int(h * s))))


def to_tk(img):
    ok, png = cv2.imencode(".png", img)
    return tk.PhotoImage(data=base64.b64encode(png.tobytes()))


def blend(original, fixed, strength):
    if strength >= 0.99:
        return fixed
    return cv2.addWeighted(original, 1 - strength, fixed, strength, 0)


def box_brightness(img, frac):
    h, w = img.shape[:2]
    x0, y0, x1, y1 = int(frac[0] * w), int(frac[1] * h), int(frac[2] * w), int(frac[3] * h)
    part = img[y0:max(y1, y0 + 1), x0:max(x1, x0 + 1)]
    return float(cv2.cvtColor(part, cv2.COLOR_BGR2GRAY).mean())


class App:
    def __init__(self, root):
        self.root = root
        root.title("Lighting test - black vs gray")
        self.paths = []
        self.images = {}          # path -> shrunk original
        self.fixed = {}           # (path, method) -> full-strength fixed picture
        self.expected = {}        # path -> expected class text
        self.model = None
        self.class_names = []
        self.labels_file_names = []   # from labels.txt: used to name detections by index
        self.boxes = {"black": DEFAULT_BOX, "gray": DEFAULT_BOX}
        self.method = "flat"
        self.strength = 1.0
        self.refs = {}            # keeps PhotoImages alive

        self.build_top()
        self.tabs = ttk.Notebook(root)
        self.tabs.pack(fill="both", expand=True, padx=8, pady=4)
        self.tab1 = tk.Frame(self.tabs)
        self.tab2 = tk.Frame(self.tabs)
        self.tab3 = tk.Frame(self.tabs)
        self.tabs.add(self.tab1, text="Original vs Fix")
        self.tabs.add(self.tab2, text="Black vs Gray")
        self.tabs.add(self.tab3, text="All fixes")
        self.build_tab1()
        self.build_tab2()
        self.build_tab3()
        self.tabs.bind("<<NotebookTabChanged>>", lambda e: self.refresh())

    # ---------------- layout ----------------
    def build_top(self):
        top = tk.Frame(self.root)
        top.pack(fill="x", padx=8, pady=6)
        tk.Button(top, text="Open photos", command=self.open_photos).pack(side="left")
        tk.Label(top, text="Photo:").pack(side="left", padx=(10, 2))
        self.photo_var = tk.StringVar()
        self.photo_box = ttk.Combobox(top, textvariable=self.photo_var, state="readonly", width=28)
        self.photo_box.pack(side="left")
        self.photo_box.bind("<<ComboboxSelected>>", lambda e: self.on_photo_changed())
        tk.Button(top, text="Load model (optional)", command=self.load_model).pack(side="left", padx=(14, 2))
        tk.Button(top, text="Labels file", command=self.load_labels).pack(side="left")
        tk.Label(top, text="Expected class:").pack(side="left", padx=(14, 2))
        self.expected_var = tk.StringVar()
        self.expected_box = ttk.Combobox(top, textvariable=self.expected_var, width=14)
        self.expected_box.pack(side="left")
        self.expected_box.bind("<<ComboboxSelected>>", lambda e: self.on_expected_changed(self.photo_var, self.expected_var))
        self.expected_box.bind("<KeyRelease>", lambda e: self.on_expected_changed(self.photo_var, self.expected_var))

        row2 = tk.Frame(self.root)
        row2.pack(fill="x", padx=8)
        tk.Label(row2, text="Strength:").pack(side="left")
        self.strength_scale = ttk.Scale(row2, from_=0, to=100, length=220, command=lambda v: None)
        self.strength_scale.set(100)
        self.strength_scale.pack(side="left", padx=4)
        self.strength_scale.bind("<ButtonRelease-1>", lambda e: self.on_strength_changed())
        self.strength_label = tk.Label(row2, text="100%")
        self.strength_label.pack(side="left")
        self.status = tk.Label(row2, text="  Open photos to start", anchor="w")
        self.status.pack(side="left", padx=14)

    def build_tab1(self):
        pics = tk.Frame(self.tab1)
        pics.pack(pady=6)
        left = tk.Frame(pics)
        left.pack(side="left", padx=8)
        tk.Label(left, text="ORIGINAL", font=("Arial", 10, "bold")).pack()
        self.t1_orig = tk.Label(left, bd=1, relief="solid")
        self.t1_orig.pack()
        self.t1_orig_info = tk.Label(left, text="", wraplength=BIG[0], justify="left")
        self.t1_orig_info.pack()
        right = tk.Frame(pics)
        right.pack(side="left", padx=8)
        self.t1_fix_title = tk.Label(right, text="FIX", font=("Arial", 10, "bold"))
        self.t1_fix_title.pack()
        self.t1_fix = tk.Label(right, bd=1, relief="solid")
        self.t1_fix.pack()
        self.t1_fix_info = tk.Label(right, text="", wraplength=BIG[0], justify="left")
        self.t1_fix_info.pack()
        tk.Button(self.tab1, text="Check both with model", command=self.check_tab1).pack()

        tk.Label(self.tab1, text="Fixes - slide sideways, click one to see it above").pack(anchor="w", padx=8)
        strip_frame = tk.Frame(self.tab1)
        strip_frame.pack(fill="x", padx=8, pady=2)
        self.strip_canvas = tk.Canvas(strip_frame, height=THUMB + 50)
        self.strip_scroll = ttk.Scrollbar(strip_frame, orient="horizontal", command=self.strip_canvas.xview)
        self.strip_canvas.configure(xscrollcommand=self.strip_scroll.set)
        self.strip_canvas.pack(fill="x")
        self.strip_scroll.pack(fill="x")
        self.strip_inner = tk.Frame(self.strip_canvas)
        self.strip_canvas.create_window((0, 0), window=self.strip_inner, anchor="nw")

    def build_tab2(self):
        pick = tk.Frame(self.tab2)
        pick.pack(fill="x", pady=4)
        tk.Label(pick, text="Black photo:").pack(side="left", padx=(8, 2))
        self.black_var = tk.StringVar()
        self.black_box = ttk.Combobox(pick, textvariable=self.black_var, state="readonly", width=24)
        self.black_box.pack(side="left")
        self.black_box.bind("<<ComboboxSelected>>", lambda e: self.refresh())
        tk.Label(pick, text="Gray photo:").pack(side="left", padx=(14, 2))
        self.gray_var = tk.StringVar()
        self.gray_box = ttk.Combobox(pick, textvariable=self.gray_var, state="readonly", width=24)
        self.gray_box.pack(side="left")
        self.gray_box.bind("<<ComboboxSelected>>", lambda e: self.refresh())
        tk.Label(pick, text="Fix:").pack(side="left", padx=(14, 2))
        self.t2_method_var = tk.StringVar(value=self.method)
        self.t2_method_box = ttk.Combobox(pick, textvariable=self.t2_method_var, values=METHODS,
                                          state="readonly", width=12)
        self.t2_method_box.pack(side="left")
        self.t2_method_box.bind("<<ComboboxSelected>>", lambda e: self.on_method_changed(self.t2_method_var.get()))
        tk.Button(pick, text="Check with model", command=self.check_tab2).pack(side="left", padx=14)
        pick2 = tk.Frame(self.tab2)
        pick2.pack(fill="x", pady=2)
        tk.Label(pick2, text="Black photo should be:").pack(side="left", padx=(8, 2))
        self.black_exp_var = tk.StringVar()
        self.black_exp_box = ttk.Combobox(pick2, textvariable=self.black_exp_var, width=14)
        self.black_exp_box.pack(side="left")
        self.black_exp_box.bind("<<ComboboxSelected>>", lambda e: self.on_expected_changed(self.black_var, self.black_exp_var))
        self.black_exp_box.bind("<KeyRelease>", lambda e: self.on_expected_changed(self.black_var, self.black_exp_var))
        tk.Label(pick2, text="Gray photo should be:").pack(side="left", padx=(14, 2))
        self.gray_exp_var = tk.StringVar()
        self.gray_exp_box = ttk.Combobox(pick2, textvariable=self.gray_exp_var, width=14)
        self.gray_exp_box.pack(side="left")
        self.gray_exp_box.bind("<<ComboboxSelected>>", lambda e: self.on_expected_changed(self.gray_var, self.gray_exp_var))
        self.gray_exp_box.bind("<KeyRelease>", lambda e: self.on_expected_changed(self.gray_var, self.gray_exp_var))
        tk.Label(self.tab2, text="Drag with the mouse on an ORIGINAL picture to choose the part to measure.").pack(anchor="w", padx=8)

        grid = tk.Frame(self.tab2)
        grid.pack(pady=4)
        self.t2 = {}
        titles = [("black_orig", "BLACK - original"), ("black_fix", "BLACK - fix"),
                  ("gray_orig", "GRAY - original"), ("gray_fix", "GRAY - fix")]
        for col, (key, title) in enumerate(titles):
            f = tk.Frame(grid)
            f.grid(row=0, column=col, padx=4)
            tk.Label(f, text=title, font=("Arial", 9, "bold")).pack()
            canvas = tk.Canvas(f, width=SMALL[0], height=SMALL[1], bd=1, relief="solid", cursor="crosshair" if "orig" in key else "")
            canvas.pack()
            info = tk.Label(f, text="", wraplength=SMALL[0], justify="left")
            info.pack()
            self.t2[key] = {"canvas": canvas, "info": info, "size": (SMALL[0], SMALL[1]), "drag": None}
            if "orig" in key:
                which = "black" if key.startswith("black") else "gray"
                canvas.bind("<ButtonPress-1>", lambda e, w=which, k=key: self.drag_start(e, w, k))
                canvas.bind("<B1-Motion>", lambda e, w=which, k=key: self.drag_move(e, w, k))
                canvas.bind("<ButtonRelease-1>", lambda e, w=which, k=key: self.drag_end(e, w, k))

        self.gap_label = tk.Label(self.tab2, text="", font=("Arial", 10, "bold"))
        self.gap_label.pack(anchor="w", padx=8, pady=(6, 0))
        self.gap_tree = ttk.Treeview(self.tab2, columns=("black", "gray", "gap"), height=8)
        self.gap_tree.heading("#0", text="Fix")
        self.gap_tree.heading("black", text="Black brightness")
        self.gap_tree.heading("gray", text="Gray brightness")
        self.gap_tree.heading("gap", text="Gap (gray - black)")
        self.gap_tree.column("#0", width=120)
        for c in ("black", "gray", "gap"):
            self.gap_tree.column(c, width=210 if c == "gap" else 130, anchor="center")
        self.gap_tree.pack(anchor="w", padx=8)
        self.gap_tree.bind("<<TreeviewSelect>>", lambda e: self.on_gap_row())

    def build_tab3(self):
        frame = tk.Frame(self.tab3)
        frame.pack(fill="both", expand=True)
        self.all_canvas = tk.Canvas(frame)
        vs = ttk.Scrollbar(frame, orient="vertical", command=self.all_canvas.yview)
        hs = ttk.Scrollbar(frame, orient="horizontal", command=self.all_canvas.xview)
        self.all_canvas.configure(yscrollcommand=vs.set, xscrollcommand=hs.set)
        vs.pack(side="right", fill="y")
        hs.pack(side="bottom", fill="x")
        self.all_canvas.pack(side="left", fill="both", expand=True)

    # ---------------- loading ----------------
    def open_photos(self):
        paths = filedialog.askopenfilenames(
            title="Pick photos", filetypes=[("Images", "*.jpg *.jpeg *.png *.bmp")])
        if not paths:
            return
        self.paths = list(paths)
        self.images = {}
        self.fixed = {}
        for p in self.paths:
            self.expected.setdefault(p, "")
        names = [os.path.basename(p) for p in self.paths]
        for box in (self.photo_box, self.black_box, self.gray_box):
            box["values"] = names
        self.photo_box.current(0)
        self.black_box.current(0)
        self.gray_box.current(min(1, len(names) - 1))
        self.status.config(text=f"  {len(names)} photos loaded")
        self.on_photo_changed()

    def load_model(self):
        path = filedialog.askopenfilename(title="Choose model", filetypes=[("Model", "*.pt *.tflite")])
        if not path:
            return
        self.status.config(text="  Loading model...")
        self.root.update()
        try:
            from ultralytics import YOLO
            self.model = YOLO(path, task="detect")
            self.labels_file_names = []
            if path.lower().endswith(".tflite"):
                # a .tflite usually has no class names inside, and asking for them loads the model
                # a second time (that can fail). Use labels.txt from the same folder instead.
                labels = os.path.join(os.path.dirname(path), "labels.txt")
                if os.path.exists(labels):
                    with open(labels, encoding="utf-8") as f:
                        self.class_names = [line.strip() for line in f if line.strip()]
                    self.labels_file_names = list(self.class_names)
                else:
                    self.class_names = []
            else:
                names = getattr(self.model, "names", {}) or {}
                self.class_names = [str(v) for v in (names.values() if isinstance(names, dict) else names)]
        except Exception:
            import traceback
            self.model = None
            messagebox.showerror("Model error", traceback.format_exc()[-1500:])
            self.status.config(text="  Model not loaded")
            return
        self.set_class_values()
        note = ""
        if path.lower().endswith(".tflite") and not self.class_names:
            note = "  -> no labels.txt next to it: click 'Labels file' and pick it"
        self.status.config(text="  Model: " + os.path.basename(path) + f" ({len(self.class_names)} classes)" + note)

    def load_labels(self):
        path = filedialog.askopenfilename(title="Choose labels file", filetypes=[("Text", "*.txt"), ("All", "*.*")])
        if not path:
            return
        with open(path, encoding="utf-8") as f:
            self.class_names = [line.strip() for line in f if line.strip()]
        self.labels_file_names = list(self.class_names)
        self.set_class_values()
        self.status.config(text=f"  {len(self.class_names)} class names loaded")

    def set_class_values(self):
        for box in (self.expected_box, self.black_exp_box, self.gray_exp_box):
            box["values"] = self.class_names

    # ---------------- helpers ----------------
    def path_of(self, name):
        for p in self.paths:
            if os.path.basename(p) == name:
                return p
        return None

    def get_image(self, path):
        if path not in self.images:
            img = cv2.imread(path)
            if img is None:
                raise ValueError("Cannot read " + path)
            self.images[path] = shrink(img)
        return self.images[path]

    def get_fixed(self, path, method):
        key = (path, method)
        if key not in self.fixed:
            self.fixed[key] = MAKERS[method](self.get_image(path))
        return self.fixed[key]

    def shown(self, path, method):
        """The picture for this photo + fix at the chosen strength."""
        return blend(self.get_image(path), self.get_fixed(path, method), self.strength)

    def current_path(self):
        return self.path_of(self.photo_var.get())

    def detect(self, img):
        result = self.model(img, conf=0.5, verbose=False)[0]
        found = []
        for b in result.boxes:
            index = int(b.cls)
            if index < len(self.labels_file_names):
                name = self.labels_file_names[index]      # labels.txt wins (a .tflite often has no names)
            else:
                name = result.names[index]
            found.append((name, float(b.conf)))
        return found

    def verdict(self, img, expected):
        if self.model is None:
            return f"average brightness {box_brightness(img, (0, 0, 1, 1)):.0f}   (no model loaded)"
        found = self.detect(img)
        text = ", ".join(f"{n} {c:.2f}" for n, c in found) or "nothing found"
        if expected:
            names = [n.lower() for n, c in found]
            if expected.lower() in names:
                return f"{text}  -> OK (expected {expected})"
            return f"{text}  -> WRONG (expected {expected})"
        return text + "   (no expected class set)"

    # ---------------- events ----------------
    def on_photo_changed(self):
        path = self.current_path()
        self.expected_var.set(self.expected.get(path, "") if path else "")
        self.refresh()

    def on_expected_changed(self, photo_var, expected_var):
        path = self.path_of(photo_var.get())
        if path:
            self.expected[path] = expected_var.get().strip()

    def on_strength_changed(self):
        self.strength = float(self.strength_scale.get()) / 100.0
        self.strength_label.config(text=f"{int(self.strength * 100)}%")
        self.refresh()

    def on_method_changed(self, method):
        self.method = method
        self.t2_method_var.set(method)
        self.refresh()

    def on_gap_row(self):
        sel = self.gap_tree.selection()
        if sel:
            self.on_method_changed(self.gap_tree.item(sel[0], "text"))

    # ---------------- drawing ----------------
    def refresh(self):
        if not self.paths:
            return
        try:
            tab = self.tabs.index(self.tabs.select())
            if tab == 0:
                self.draw_tab1()
            elif tab == 1:
                self.draw_tab2()
            else:
                self.draw_tab3()
        except Exception as e:
            messagebox.showerror("Error", str(e))

    def draw_tab1(self):
        path = self.current_path()
        if not path:
            return
        orig = self.get_image(path)
        fix = self.shown(path, self.method)
        self.refs["t1o"] = to_tk(fit(orig, BIG))
        self.refs["t1f"] = to_tk(fit(fix, BIG))
        self.t1_orig.config(image=self.refs["t1o"])
        self.t1_fix.config(image=self.refs["t1f"])
        self.t1_fix_title.config(text=f"FIX: {self.method}  ({int(self.strength * 100)}%)")
        self.t1_orig_info.config(text=f"average brightness {box_brightness(orig, (0, 0, 1, 1)):.0f}")
        self.t1_fix_info.config(text=f"average brightness {box_brightness(fix, (0, 0, 1, 1)):.0f}")
        for child in self.strip_inner.winfo_children():
            child.destroy()
        self.refs["strip"] = []
        for m in METHODS:
            thumb = to_tk(fit(self.shown(path, m), (THUMB, THUMB)))
            self.refs["strip"].append(thumb)
            cell = tk.Frame(self.strip_inner, bd=3, relief="solid" if m == self.method else "flat")
            cell.pack(side="left", padx=3)
            pic = tk.Label(cell, image=thumb)
            pic.pack()
            tk.Label(cell, text=m).pack()
            pic.bind("<Button-1>", lambda e, name=m: self.on_method_changed(name))
        self.strip_inner.update_idletasks()
        self.strip_canvas.configure(scrollregion=self.strip_canvas.bbox("all"))

    def check_tab1(self):
        path = self.current_path()
        if not path:
            return
        if self.model is None:
            messagebox.showinfo("Model", "Load a model first (optional step, only needed for this button).")
            return
        expected = self.expected.get(path, "")
        try:
            self.t1_orig_info.config(text=self.verdict(self.get_image(path), expected))
            self.t1_fix_info.config(text=self.verdict(self.shown(path, self.method), expected))
        except Exception as e:
            messagebox.showerror("Model error", str(e))

    def show_on_canvas(self, key, img, box=None):
        item = self.t2[key]
        canvas = item["canvas"]
        small = fit(img, SMALL)
        h, w = small.shape[:2]
        item["size"] = (w, h)
        if box is not None:
            x0, y0, x1, y1 = int(box[0] * w), int(box[1] * h), int(box[2] * w), int(box[3] * h)
            cv2.rectangle(small, (x0, y0), (x1, y1), (0, 0, 255), 2)
        self.refs[key] = to_tk(small)
        canvas.delete("all")
        canvas.config(width=w, height=h)
        canvas.create_image(0, 0, image=self.refs[key], anchor="nw")

    def draw_tab2(self):
        black = self.path_of(self.black_var.get())
        gray = self.path_of(self.gray_var.get())
        if not black or not gray:
            return
        method = self.method
        self.t2_method_var.set(method)
        self.black_exp_var.set(self.expected.get(black, ""))
        self.gray_exp_var.set(self.expected.get(gray, ""))
        pairs = [("black", black), ("gray", gray)]
        means = {}
        for which, path in pairs:
            orig = self.get_image(path)
            fix = self.shown(path, method)
            box = self.boxes[which]
            self.show_on_canvas(which + "_orig", orig, box)
            self.show_on_canvas(which + "_fix", fix, box)
            o = box_brightness(orig, box)
            f = box_brightness(fix, box)
            means[which] = (o, f)
            self.t2[which + "_orig"]["info"].config(text=f"part brightness {o:.0f}")
            self.t2[which + "_fix"]["info"].config(text=f"part brightness {f:.0f}")
        gap_o = means["gray"][0] - means["black"][0]
        gap_f = means["gray"][1] - means["black"][1]
        self.gap_label.config(text=f"Gap gray - black:  original {gap_o:+.0f}   |   {method} {gap_f:+.0f}   (bigger = easier to tell apart)")

        for row in self.gap_tree.get_children():
            self.gap_tree.delete(row)
        best = None
        rows = []
        for m in METHODS:
            b = box_brightness(self.shown(black, m), self.boxes["black"])
            g = box_brightness(self.shown(gray, m), self.boxes["gray"])
            rows.append((m, b, g, g - b))
            if m not in ("bw",) and (best is None or g - b > best[3]):
                best = (m, b, g, g - b)
        for m, b, g, gap in rows:
            star = "  <- biggest gap" if best and m == best[0] else ""
            self.gap_tree.insert("", "end", text=m, values=(f"{b:.0f}", f"{g:.0f}", f"{gap:+.0f}{star}"))

    def check_tab2(self):
        if self.model is None:
            messagebox.showinfo("Model", "Load a model first (optional step, only needed for this button).")
            return
        black = self.path_of(self.black_var.get())
        gray = self.path_of(self.gray_var.get())
        if not black or not gray:
            return
        try:
            for which, path in (("black", black), ("gray", gray)):
                expected = self.expected.get(path, "")
                self.t2[which + "_orig"]["info"].config(text=self.verdict(self.get_image(path), expected))
                self.t2[which + "_fix"]["info"].config(text=self.verdict(self.shown(path, self.method), expected))
        except Exception as e:
            messagebox.showerror("Model error", str(e))

    def draw_tab3(self):
        path = self.current_path()
        if not path:
            return
        items = [(m, self.shown(path, m)) for m in METHODS]
        sheet = make_sheet(items, columns=4, tile_width=300)
        self.refs["sheet"] = to_tk(sheet)
        self.all_canvas.delete("all")
        self.all_canvas.create_image(0, 0, image=self.refs["sheet"], anchor="nw")
        self.all_canvas.configure(scrollregion=(0, 0, sheet.shape[1], sheet.shape[0]))

    # ---------------- drag a box on an original picture ----------------
    def drag_start(self, event, which, key):
        self.t2[key]["drag"] = (event.x, event.y)

    def drag_move(self, event, which, key):
        item = self.t2[key]
        if not item["drag"]:
            return
        canvas = item["canvas"]
        canvas.delete("rubber")
        x0, y0 = item["drag"]
        canvas.create_rectangle(x0, y0, event.x, event.y, outline="red", width=2, tags="rubber")

    def drag_end(self, event, which, key):
        item = self.t2[key]
        if not item["drag"]:
            return
        w, h = item["size"]
        x0, y0 = item["drag"]
        item["drag"] = None
        xa, xb = sorted((max(0, min(w, x0)), max(0, min(w, event.x))))
        ya, yb = sorted((max(0, min(h, y0)), max(0, min(h, event.y))))
        if xb - xa < 4 or yb - ya < 4:
            return                       # a click, not a box
        self.boxes[which] = (xa / w, ya / h, xb / w, yb / h)
        self.refresh()


if __name__ == "__main__":
    root = tk.Tk()
    root.geometry("1250x800")
    App(root)
    root.mainloop()
