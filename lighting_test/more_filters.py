"""
more_filters.py -- extra light fixes for the black-vs-gray problem.

  Flash makes BLACK look GRAY (a bright glare patch on the part).
  Shadow makes GRAY look BLACK (a dark patch on the part).

Every filter here changes only the brightness (L of LAB), the colours stay.
lighting_test.py imports NEW_METHODS / NEW_MAKERS from this file, so they show up
in the sheet, the gap table and the model test together with the older versions.

Libraries used: OpenCV + numpy always, scikit-image only for sk_clahe and rolling_ball
(if scikit-image is not installed those two just return the photo unchanged).
"""

import cv2
import numpy as np

try:
    from skimage import exposure, restoration
except ImportError:          # the other filters still work without it
    exposure = None
    restoration = None

NEW_METHODS = ["sk_clahe", "rolling_ball", "homomorphic", "flash_fix", "shadow_lift",
               "light_balance", "flat_edge", "gray_world"]


# ---------- small helpers ----------

def split_lab(img):
    l, a, b = cv2.split(cv2.cvtColor(img, cv2.COLOR_BGR2LAB))
    return l, a, b


def join_lab(l, a, b):
    return cv2.cvtColor(cv2.merge([np.clip(l, 0, 255).astype(np.uint8), a, b]), cv2.COLOR_LAB2BGR)


def light_map(l, sigma_fraction):
    """The 'light' = very blurred brightness. Done on a small copy (fast), then stretched back."""
    h, w = l.shape
    scale = 256.0 / max(h, w)
    small = cv2.resize(l.astype(np.float32), (max(1, int(w * scale)), max(1, int(h * scale))),
                       interpolation=cv2.INTER_AREA)
    sigma = max(small.shape) * sigma_fraction
    small = cv2.GaussianBlur(small, (0, 0), sigma)
    light = cv2.resize(small, (w, h), interpolation=cv2.INTER_LINEAR)
    return np.maximum(light, 1.0)


# ---------- the filters ----------

def make_sk_clahe(img):
    """CLAHE from scikit-image (a second CLAHE to compare with OpenCV's)."""
    if exposure is None:
        return img.copy()
    l, a, b = split_lab(img)
    new_l = exposure.equalize_adapthist(l, kernel_size=max(l.shape) // 8, clip_limit=0.02) * 255.0
    return join_lab(new_l, a, b)


def make_rolling_ball(img):
    """Background removal with the 'rolling ball' (scikit-image): estimates the light under the part."""
    if restoration is None:
        return img.copy()
    l, a, b = split_lab(img)
    h, w = l.shape
    scale = 400.0 / max(h, w)
    small = cv2.resize(l, (max(1, int(w * scale)), max(1, int(h * scale))), interpolation=cv2.INTER_AREA)
    background = restoration.rolling_ball(small, radius=60).astype(np.float32)
    background = cv2.resize(background, (w, h), interpolation=cv2.INTER_LINEAR)
    background = np.maximum(background, 1.0)
    new_l = l.astype(np.float32) / background * float(background.mean())
    return join_lab(new_l, a, b)


def make_homomorphic(img):
    """Homomorphic filter: in the log picture, damp the slow light and keep the fast detail."""
    l, a, b = split_lab(img)
    log_l = np.log1p(l.astype(np.float32))
    spectrum = np.fft.fftshift(np.fft.fft2(log_l))
    h, w = l.shape
    y, x = np.ogrid[:h, :w]
    dist2 = (y - h / 2.0) ** 2 + (x - w / 2.0) ** 2
    cutoff = max(h, w) * 0.05
    gamma_low, gamma_high = 0.5, 1.5             # <1 damps the light, >1 keeps the detail
    mask = (gamma_high - gamma_low) * (1.0 - np.exp(-dist2 / (2.0 * cutoff ** 2))) + gamma_low
    result = np.real(np.fft.ifft2(np.fft.ifftshift(spectrum * mask)))
    new_l = np.expm1(result)
    low, high = np.percentile(new_l, 1), np.percentile(new_l, 99)
    new_l = (new_l - low) / max(high - low, 1e-6) * 255.0
    return join_lab(new_l, a, b)


def make_flash_fix(img):
    """Flash: pull a bright glare patch down towards the normal level (black stays black)."""
    l, a, b = split_lab(img)
    lf = l.astype(np.float32)
    light = light_map(lf, 0.08)
    normal = float(np.median(light))
    glare = np.maximum(light - normal, 0.0)       # how much brighter than normal this area is
    new_l = lf - glare * 1.0
    # pixels burnt to white have no detail left, fill them from the neighbours
    burnt = (l >= 250).astype(np.uint8) * 255
    if burnt.any():
        burnt = cv2.dilate(burnt, np.ones((5, 5), np.uint8))
        filled = cv2.inpaint(np.clip(new_l, 0, 255).astype(np.uint8), burnt, 5, cv2.INPAINT_TELEA)
        new_l = filled.astype(np.float32)
    return join_lab(new_l, a, b)


def make_shadow_lift(img):
    """Shadow: lift a dark patch up towards the normal level (gray does not turn black)."""
    l, a, b = split_lab(img)
    lf = l.astype(np.float32)
    light = light_map(lf, 0.05)                   # smaller blur than flat -> follows shadow edges
    normal = float(np.median(light))
    gain = np.clip(normal / light, 1.0, 2.5)      # only lift, never darken, at most 2.5x
    return join_lab(lf * gain, a, b)


def make_light_balance(img):
    """Flash fix and shadow lift together: bring every area to the normal level."""
    l, a, b = split_lab(img)
    lf = l.astype(np.float32)
    light = light_map(lf, 0.06)
    normal = float(np.median(light))
    gain = np.clip(normal / light, 0.6, 2.5)
    return join_lab(lf * gain, a, b)


def make_flat_edge(img):
    """Like flat, but the light is smoothed with a bilateral filter so hard shadow edges stay in it.
    Careful: a real black/gray border can also stay in the 'light' and get divided out. Test it."""
    l, a, b = split_lab(img)
    lf = l.astype(np.float32)
    h, w = l.shape
    scale = 256.0 / max(h, w)
    small = cv2.resize(lf, (max(1, int(w * scale)), max(1, int(h * scale))), interpolation=cv2.INTER_AREA)
    for _ in range(3):
        small = cv2.bilateralFilter(small, 9, 40, 15)
    small = cv2.GaussianBlur(small, (0, 0), max(small.shape) * 0.04)
    light = np.maximum(cv2.resize(small, (w, h), interpolation=cv2.INTER_LINEAR), 1.0)
    return join_lab(lf / light * float(light.mean()), a, b)


def make_gray_world(img):
    """White balance by 'gray world' (each colour channel gets the same average). Fixes a colour cast only."""
    f = img.astype(np.float32)
    means = f.reshape(-1, 3).mean(axis=0)
    f *= means.mean() / np.maximum(means, 1.0)
    return np.clip(f, 0, 255).astype(np.uint8)


NEW_MAKERS = {
    "sk_clahe": make_sk_clahe,
    "rolling_ball": make_rolling_ball,
    "homomorphic": make_homomorphic,
    "flash_fix": make_flash_fix,
    "shadow_lift": make_shadow_lift,
    "light_balance": make_light_balance,
    "flat_edge": make_flat_edge,
    "gray_world": make_gray_world,
}
