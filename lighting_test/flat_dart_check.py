# Python mirror of the Dart flat filter (only simple loops / LUTs, so it can be written 1:1 in Dart)
import sys, numpy as np, cv2
sys.path.insert(0, __import__('os').path.dirname(__import__('os').path.abspath(__file__)))
import lighting_test as lt

XN, ZN = 0.950456, 1.088754
def lin_lut():
    v = np.arange(256)/255.0
    return np.where(v <= 0.04045, v/12.92, ((v+0.055)/1.055)**2.4)
LIN = lin_lut()
def f(t): return np.where(t > 0.008856, np.cbrt(t), 7.787*t + 16/116)
def to_lab8(bgr):
    b, g, r = [LIN[bgr[..., i]] for i in range(3)]
    x = (0.412453*r + 0.357580*g + 0.180423*b)/XN
    y = 0.212671*r + 0.715160*g + 0.072169*b
    z = (0.019334*r + 0.119193*g + 0.950227*b)/ZN
    fx, fy, fz = f(x), f(y), f(z)
    L = np.where(y > 0.008856, 116*fy - 16, 903.3*y)
    a = 500*(fx-fy); bb = 200*(fy-fz)
    r8 = lambda v: np.clip(np.floor(v+0.5), 0, 255).astype(np.uint8)
    return r8(L*255/100), r8(a+128), r8(bb+128)
def from_lab8(L8, a8, b8):
    L = L8.astype(np.float64)*100/255.0; a = a8.astype(np.float64)-128; b = b8.astype(np.float64)-128
    fy = np.where(L > 7.9996, (L+16)/116, 7.787*(L/903.3)+16/116)
    fx = fy + a/500; fz = fy - b/200
    inv = lambda t: np.where(t > 0.206893, t**3, (t-16/116)/7.787)
    X, Y, Z = inv(fx)*XN, inv(fy), inv(fz)*ZN
    R = 3.240479*X - 1.537150*Y - 0.498535*Z
    G = -0.969256*X + 1.875991*Y + 0.041556*Z
    B = 0.055648*X - 0.204043*Y + 1.057311*Z
    enc = lambda v: np.floor(np.where(v <= 0.0031308, 12.92*v, 1.055*np.clip(v,0,1)**(1/2.4)-0.055).clip(0,1)*255+0.5).astype(np.uint8)
    return np.dstack([enc(B), enc(G), enc(R)])
def gauss1d(sigma):
    rad = int(np.ceil(3*sigma)); x = np.arange(-rad, rad+1)
    k = np.exp(-x*x/(2*sigma*sigma)); return k/k.sum(), rad
def blur_axis(a, k, rad, axis):
    n = a.shape[axis]; out = np.zeros_like(a)
    for i, w in enumerate(k):
        off = i - rad
        idx = np.arange(n) + off
        idx = np.abs(idx); idx = np.where(idx > n-1, 2*(n-1)-idx, idx)   # reflect101
        out += w * np.take(a, idx, axis=axis)
    return out
def flat(bgr):
    h, w = bgr.shape[:2]
    L8, a8, b8 = to_lab8(bgr)
    sigma = max(h, w)/6.0
    k = max(1, max(h, w)//256)
    sh, sw = -(-h//k), -(-w//k)
    pad = np.zeros((sh*k, sw*k)); cnt = np.zeros((sh*k, sw*k))
    pad[:h, :w] = L8; cnt[:h, :w] = 1
    small = pad.reshape(sh, k, sw, k).sum((1, 3)); c = cnt.reshape(sh, k, sw, k).sum((1, 3))
    small = small / c
    ker, rad = gauss1d(sigma/k)
    sm = blur_axis(blur_axis(small, ker, rad, 0), ker, rad, 1)
    ys = np.clip((np.arange(h)+0.5)/k - 0.5, 0, sh-1); xs = np.clip((np.arange(w)+0.5)/k - 0.5, 0, sw-1)
    y0 = np.floor(ys).astype(int); y1 = np.minimum(y0+1, sh-1); fy = (ys-y0)[:, None]
    x0 = np.floor(xs).astype(int); x1 = np.minimum(x0+1, sw-1); fx = (xs-x0)[None, :]
    light = (sm[y0][:, x0]*(1-fy)*(1-fx) + sm[y0][:, x1]*(1-fy)*fx + sm[y1][:, x0]*fy*(1-fx) + sm[y1][:, x1]*fy*fx)
    light = np.maximum(light, 1.0)
    mean = light.mean()
    newL = np.clip(L8.astype(np.float64)/light*mean, 0, 255).astype(np.uint8)
    return from_lab8(newL, a8, b8)

if __name__ == '__main__':
    import glob
    imgs = glob.glob('/home/user/ai-vision-platform/test_image/**/*.[jp][pn]g', recursive=True)[:2]
    rng = np.random.default_rng(1)
    yy, xx = np.mgrid[0:900, 0:1200]
    syn = np.dstack([(60+120*xx/1200 + 20*np.sin(yy/30)), (50+100*yy/900), (80+90*(xx+yy)/2100)]) + rng.normal(0, 6, (900, 1200, 3))
    tests = [('synthetic', np.clip(syn, 0, 255).astype(np.uint8))] + [(p.split('/')[-1], cv2.imread(p)) for p in imgs]
    for name, im in tests:
        if im is None: continue
        ref = lt.make_flat(im); mine = flat(im)
        d = np.abs(ref.astype(int)-mine.astype(int))
        print(f'{name:30s} {im.shape} mean diff {d.mean():.3f}  max {d.max()}  >3: {(d>3).mean()*100:.2f}%')
