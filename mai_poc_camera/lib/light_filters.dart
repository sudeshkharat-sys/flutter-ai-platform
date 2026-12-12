import 'dart:math' as math;
import 'dart:typed_data';

import 'package:flutter/foundation.dart';
import 'package:image/image.dart' as img;

import 'flat_filter.dart';

// ---------------------------------------------------------------------------------------------
// Light fixes to test on the phone, the same ideas as lighting_test/more_filters.py:
//   Flash makes BLACK look GRAY (glare patch).   Shadow makes GRAY look BLACK (dark patch).
//
// How they work here (kept simple): find the brightness (luma) of every pixel, change it, then
// multiply the red/green/blue of that pixel by new/old brightness, so the colours stay.
// This is close to the Python versions, not identical (Python works on the LAB L channel).
// "flat" is the exact copy of the Python version from flat_filter.dart.
//
// Three groups, so they are never mixed up:
//   lightFilters       = colour kept, the earlier fixes (the light changes, the colours stay)
//   newFilters         = colour kept, the 8 newer fixes from lighting_test/more_filters.py
//   blackWhiteFilters  = the result is a black-and-white (monochrome) picture
//   newBwFilters       = the 8 new fixes turned black and white (<fix>_bw). The phone screens show only
//                        newFilters + newBwFilters for now.
//
// Not ported: lightness, edges (black-and-white), flat_clahe. The 8 new fixes are all here, written by hand
// (no OpenCV / scikit-image on the phone), so they are close to the PC versions, not identical.
// Add them only if the PC test (score_filters.py) shows they win.
// ---------------------------------------------------------------------------------------------

/// Names of all filters. The saved copy is named <picture>_<name>.jpg
const List<String> lightFilters = [
  'flat',
  'gamma',
  'clahe',
  'retinex',
];

/// The 8 newer fixes (colours kept), same names as in lighting_test/more_filters.py.
const List<String> newFilters = [
  'sk_clahe',
  'rolling_ball',
  'homomorphic',
  'flash_fix',
  'shadow_lift',
  'light_balance',
  'flat_edge',
  'gray_world',
];

/// Black-and-white (monochrome) versions.
const List<String> blackWhiteFilters = [
  'gray',
  'bw',
  'red_ch',
  'green_ch',
  'blue_ch',
  'value',
  'gray_flat',
  'gray_clahe',
  'gray_flat_clahe',
  'stretch',
];

/// The same 8 new fixes, but the result is turned into a black-and-white (monochrome) picture.
/// Name = <fix>_bw, saved as <picture>_<fix>_bw.jpg
final List<String> newBwFilters = [for (final f in newFilters) '${f}_bw'];

/// Every filter (the camera and Upload photo screens show only newFilters and newBwFilters for now;
/// the earlier groups are kept here so old saved copies are still recognised and can be shown again).
final List<String> allLightFilters = [...lightFilters, ...newFilters, ...blackWhiteFilters, ...newBwFilters];

/// True when the file name ends with _<filter>.jpg (a copy made by one of the filters).
bool isFilterCopy(String path) => _filterOf(path) != '';

/// The filter name a saved copy was made with ('' if it is not a filter copy).
/// The LONGEST match wins: gray_flat must not be read as flat.
String _filterOf(String path) {
  var best = '';
  for (final f in allLightFilters) {
    if (path.endsWith('_$f.jpg') && f.length > best.length) best = f;
  }
  return best;
}

/// 'flash_fix' -> 'FLASH FIX' (for the small label in the gallery)
String filterLabel(String path) => _filterOf(path).replaceAll('_', ' ').toUpperCase();

// ---------- helpers ----------

/// Brightness of every pixel, 0..255 (same weights as a gray picture).
Float32List _luma(img.Image im) {
  final out = Float32List(im.width * im.height);
  var i = 0;
  for (final p in im) {
    out[i++] = 0.299 * p.r + 0.587 * p.g + 0.114 * p.b;
  }
  return out;
}

/// The "light": very blurred brightness. Done on a small copy (about 256 px) and stretched back.
/// sigmaFraction = blur size as a part of the longest side (0.05 = 5 percent).
Float32List _lightMap(Float32List luma, int w, int h, double sigmaFraction) {
  final k = math.max(1, (math.max(w, h) / 256).ceil());
  final sw = (w + k - 1) ~/ k;
  final sh = (h + k - 1) ~/ k;
  var small = Float32List(sw * sh);
  final count = Float32List(sw * sh);
  for (var y = 0; y < h; y++) {
    for (var x = 0; x < w; x++) {
      final s = (y ~/ k) * sw + (x ~/ k);
      small[s] += luma[y * w + x];
      count[s] += 1;
    }
  }
  for (var i = 0; i < small.length; i++) {
    small[i] /= count[i];
  }

  // Gaussian kernel, then blur along x and along y
  final sigma = math.max(0.8, math.max(sw, sh) * sigmaFraction);
  final rad = (3 * sigma).ceil();
  final kernel = Float32List(2 * rad + 1);
  var ksum = 0.0;
  for (var i = -rad; i <= rad; i++) {
    final v = math.exp(-(i * i) / (2 * sigma * sigma));
    kernel[i + rad] = v;
    ksum += v;
  }
  for (var i = 0; i < kernel.length; i++) {
    kernel[i] /= ksum;
  }
  int mirror(int i, int n) {
    if (n == 1) return 0;
    while (i < 0 || i >= n) {
      if (i < 0) i = -i;
      if (i >= n) i = 2 * (n - 1) - i;
    }
    return i;
  }

  final tmp = Float32List(sw * sh);
  for (var y = 0; y < sh; y++) {
    for (var x = 0; x < sw; x++) {
      var sum = 0.0;
      for (var j = -rad; j <= rad; j++) {
        sum += small[y * sw + mirror(x + j, sw)] * kernel[j + rad];
      }
      tmp[y * sw + x] = sum;
    }
  }
  small = Float32List(sw * sh);
  for (var y = 0; y < sh; y++) {
    for (var x = 0; x < sw; x++) {
      var sum = 0.0;
      for (var j = -rad; j <= rad; j++) {
        sum += tmp[mirror(y + j, sh) * sw + x] * kernel[j + rad];
      }
      small[y * sw + x] = sum;
    }
  }

  // stretch back to full size (bilinear)
  final light = Float32List(w * h);
  for (var y = 0; y < h; y++) {
    var fy = (y + 0.5) / k - 0.5;
    fy = fy.clamp(0, sh - 1).toDouble();
    final y0 = fy.floor();
    final y1 = math.min(y0 + 1, sh - 1);
    final wy = fy - y0;
    for (var x = 0; x < w; x++) {
      var fx = (x + 0.5) / k - 0.5;
      fx = fx.clamp(0, sw - 1).toDouble();
      final x0 = fx.floor();
      final x1 = math.min(x0 + 1, sw - 1);
      final wx = fx - x0;
      final v = small[y0 * sw + x0] * (1 - wy) * (1 - wx) +
          small[y0 * sw + x1] * (1 - wy) * wx +
          small[y1 * sw + x0] * wy * (1 - wx) +
          small[y1 * sw + x1] * wy * wx;
      light[y * w + x] = v < 1.0 ? 1.0 : v;
    }
  }
  return light;
}

/// The middle value of the light map (checks about 10000 pixels, enough for a median).
double _median(Float32List values) {
  final step = math.max(1, values.length ~/ 10000);
  final sample = <double>[];
  for (var i = 0; i < values.length; i += step) {
    sample.add(values[i]);
  }
  sample.sort();
  return sample[sample.length ~/ 2];
}

/// Sets the brightness of every pixel to newLuma and keeps the colours (scales r, g, b).
img.Image _applyLuma(img.Image src, Float32List oldLuma, Float32List newLuma) {
  final out = img.Image(width: src.width, height: src.height, numChannels: 3);
  var i = 0;
  for (final p in src) {
    final old = oldLuma[i] < 1.0 ? 1.0 : oldLuma[i];
    final scale = newLuma[i] / old;
    out.setPixelRgb(
      p.x,
      p.y,
      (p.r * scale).clamp(0, 255).round(),
      (p.g * scale).clamp(0, 255).round(),
      (p.b * scale).clamp(0, 255).round(),
    );
    i++;
  }
  return out;
}

// ---------- the filters ----------

/// Brightness corrected so the average is in the middle.
Float32List _gamma(Float32List luma) {
  var sum = 0.0;
  for (final v in luma) {
    sum += v;
  }
  final mean = (sum / luma.length).clamp(1.0, 254.0);
  final gamma = math.log(0.5) / math.log(mean / 255.0);
  final out = Float32List(luma.length);
  for (var i = 0; i < luma.length; i++) {
    out[i] = 255.0 * math.pow(luma[i] / 255.0, gamma);
  }
  return out;
}

/// CLAHE: local contrast. The picture is cut into tiles (8x8 by default), each tile gets its own histogram
/// curve (limited by clipFactor so noise is not blown up), and every pixel mixes the curves of the 4 nearest tiles.
Float32List _clahe(Float32List luma, int w, int h, {int tilesX = 8, int tilesY = 8, double clipFactor = 2.0}) {
  final tw = (w / tilesX).ceil();
  final th = (h / tilesY).ceil();
  final curves = List.generate(tilesX * tilesY, (_) => Float32List(256));
  for (var ty = 0; ty < tilesY; ty++) {
    for (var tx = 0; tx < tilesX; tx++) {
      final hist = List<double>.filled(256, 0);
      var total = 0;
      for (var y = ty * th; y < math.min(h, (ty + 1) * th); y++) {
        for (var x = tx * tw; x < math.min(w, (tx + 1) * tw); x++) {
          hist[luma[y * w + x].round().clamp(0, 255)] += 1;
          total++;
        }
      }
      if (total == 0) continue;
      // cut the tall bars and share what was cut equally
      final clip = math.max(1.0, clipFactor * total / 256);
      var extra = 0.0;
      for (var i = 0; i < 256; i++) {
        if (hist[i] > clip) {
          extra += hist[i] - clip;
          hist[i] = clip;
        }
      }
      for (var i = 0; i < 256; i++) {
        hist[i] += extra / 256;
      }
      var run = 0.0;
      final curve = curves[ty * tilesX + tx];
      for (var i = 0; i < 256; i++) {
        run += hist[i];
        curve[i] = 255.0 * run / total;
      }
    }
  }
  final out = Float32List(luma.length);
  for (var y = 0; y < h; y++) {
    final gy = ((y + 0.5) / th - 0.5).clamp(0, tilesY - 1).toDouble();
    final y0 = gy.floor();
    final y1 = math.min(y0 + 1, tilesY - 1);
    final wy = gy - y0;
    for (var x = 0; x < w; x++) {
      final gx = ((x + 0.5) / tw - 0.5).clamp(0, tilesX - 1).toDouble();
      final x0 = gx.floor();
      final x1 = math.min(x0 + 1, tilesX - 1);
      final wx = gx - x0;
      final v = luma[y * w + x].round().clamp(0, 255);
      out[y * w + x] = curves[y0 * tilesX + x0][v] * (1 - wy) * (1 - wx) +
          curves[y0 * tilesX + x1][v] * (1 - wy) * wx +
          curves[y1 * tilesX + x0][v] * wy * (1 - wx) +
          curves[y1 * tilesX + x1][v] * wy * wx;
    }
  }
  return out;
}

/// Multi scale retinex: log(brightness) minus log(blurred brightness), 3 blur sizes, stretched to 0..255.
Float32List _retinex(Float32List luma, int w, int h) {
  final total = Float32List(luma.length);
  for (final fraction in const [0.01, 0.05, 0.16]) {
    final light = _lightMap(luma, w, h, fraction);
    for (var i = 0; i < total.length; i++) {
      total[i] += math.log(luma[i] + 1.0) - math.log(light[i] + 1.0);
    }
  }
  // stretch between the 1st and 99th percentile
  final sorted = List<double>.generate(total.length ~/ 10 + 1, (i) => total[math.min(i * 10, total.length - 1)])..sort();
  final low = sorted[(sorted.length * 0.01).floor()];
  final high = sorted[math.min(sorted.length - 1, (sorted.length * 0.99).floor())];
  final range = math.max(high - low, 1e-6);
  final out = Float32List(luma.length);
  for (var i = 0; i < out.length; i++) {
    out[i] = ((total[i] - low) / range * 255.0).clamp(0.0, 255.0);
  }
  return out;
}

/// Flash: pull a bright glare patch down towards the normal level (black stays black).
Float32List _flashFix(Float32List luma, int w, int h) {
  final light = _lightMap(luma, w, h, 0.08);
  final normal = _median(light);
  final out = Float32List(luma.length);
  for (var i = 0; i < out.length; i++) {
    final glare = math.max(light[i] - normal, 0.0);
    out[i] = (luma[i] - glare).clamp(0.0, 255.0);
  }
  return out;
}

/// Shadow: lift a dark patch up towards the normal level (gray does not turn black). Only lifts, max 2.5x.
Float32List _shadowLift(Float32List luma, int w, int h) {
  final light = _lightMap(luma, w, h, 0.05);
  final normal = _median(light);
  final out = Float32List(luma.length);
  for (var i = 0; i < out.length; i++) {
    final gain = (normal / light[i]).clamp(1.0, 2.5);
    out[i] = (luma[i] * gain).clamp(0.0, 255.0);
  }
  return out;
}

/// Flash fix and shadow lift together: bring every area to the normal level.
Float32List _lightBalance(Float32List luma, int w, int h) {
  final light = _lightMap(luma, w, h, 0.06);
  final normal = _median(light);
  final out = Float32List(luma.length);
  for (var i = 0; i < out.length; i++) {
    final gain = (normal / light[i]).clamp(0.6, 2.5);
    out[i] = (luma[i] * gain).clamp(0.0, 255.0);
  }
  return out;
}

/// White balance by "gray world": each colour gets the same average. Fixes a colour cast only.
img.Image _grayWorld(img.Image src) {
  var r = 0.0, g = 0.0, b = 0.0;
  for (final p in src) {
    r += p.r;
    g += p.g;
    b += p.b;
  }
  final n = src.width * src.height;
  r = math.max(r / n, 1.0);
  g = math.max(g / n, 1.0);
  b = math.max(b / n, 1.0);
  final avg = (r + g + b) / 3.0;
  final out = img.Image(width: src.width, height: src.height, numChannels: 3);
  for (final p in src) {
    out.setPixelRgb(
      p.x,
      p.y,
      (p.r * avg / r).clamp(0, 255).round(),
      (p.g * avg / g).clamp(0, 255).round(),
      (p.b * avg / b).clamp(0, 255).round(),
    );
  }
  return out;
}

// ---------- the other 4 of the 8 new fixes (same ideas as lighting_test/more_filters.py) ----------

/// Gaussian blur of any float picture (separable, edges mirrored).
Float32List _gaussBlur(Float32List src, int w, int h, double sigma) {
  final rad = math.max(1, (3 * sigma).ceil());
  final kernel = Float32List(2 * rad + 1);
  var ksum = 0.0;
  for (var i = -rad; i <= rad; i++) {
    final v = math.exp(-(i * i) / (2 * sigma * sigma));
    kernel[i + rad] = v;
    ksum += v;
  }
  for (var i = 0; i < kernel.length; i++) {
    kernel[i] /= ksum;
  }
  int mirror(int i, int n) {
    if (n == 1) return 0;
    while (i < 0 || i >= n) {
      if (i < 0) i = -i;
      if (i >= n) i = 2 * (n - 1) - i;
    }
    return i;
  }

  final tmp = Float32List(w * h);
  for (var y = 0; y < h; y++) {
    for (var x = 0; x < w; x++) {
      var sum = 0.0;
      for (var j = -rad; j <= rad; j++) {
        sum += src[y * w + mirror(x + j, w)] * kernel[j + rad];
      }
      tmp[y * w + x] = sum;
    }
  }
  final out = Float32List(w * h);
  for (var y = 0; y < h; y++) {
    for (var x = 0; x < w; x++) {
      var sum = 0.0;
      for (var j = -rad; j <= rad; j++) {
        sum += tmp[mirror(y + j, h) * w + x] * kernel[j + rad];
      }
      out[y * w + x] = sum;
    }
  }
  return out;
}

/// A small copy of the brightness (long side about [target] px) and the factor it was shrunk by.
class _Small {
  final Float32List data;
  final int w, h, k;
  _Small(this.data, this.w, this.h, this.k);
}

_Small _shrink(Float32List luma, int w, int h, int target) {
  final k = math.max(1, (math.max(w, h) / target).ceil());
  final sw = (w + k - 1) ~/ k;
  final sh = (h + k - 1) ~/ k;
  final small = Float32List(sw * sh);
  final count = Float32List(sw * sh);
  for (var y = 0; y < h; y++) {
    for (var x = 0; x < w; x++) {
      final s = (y ~/ k) * sw + (x ~/ k);
      small[s] += luma[y * w + x];
      count[s] += 1;
    }
  }
  for (var i = 0; i < small.length; i++) {
    small[i] /= count[i];
  }
  return _Small(small, sw, sh, k);
}

/// Stretches a small picture back to full size (bilinear). Values below 1 become 1.
Float32List _stretchBack(_Small s, int w, int h) {
  final out = Float32List(w * h);
  for (var y = 0; y < h; y++) {
    var fy = (y + 0.5) / s.k - 0.5;
    fy = fy.clamp(0, s.h - 1).toDouble();
    final y0 = fy.floor();
    final y1 = math.min(y0 + 1, s.h - 1);
    final wy = fy - y0;
    for (var x = 0; x < w; x++) {
      var fx = (x + 0.5) / s.k - 0.5;
      fx = fx.clamp(0, s.w - 1).toDouble();
      final x0 = fx.floor();
      final x1 = math.min(x0 + 1, s.w - 1);
      final wx = fx - x0;
      final v = s.data[y0 * s.w + x0] * (1 - wy) * (1 - wx) +
          s.data[y0 * s.w + x1] * (1 - wy) * wx +
          s.data[y1 * s.w + x0] * wy * (1 - wx) +
          s.data[y1 * s.w + x1] * wy * wx;
      out[y * w + x] = v < 1.0 ? 1.0 : v;
    }
  }
  return out;
}

/// Divides the light out: new = luma / light * average light.
Float32List _divideLight(Float32List luma, Float32List light) {
  var sum = 0.0;
  for (final v in light) {
    sum += v;
  }
  final mean = sum / light.length;
  final out = Float32List(luma.length);
  for (var i = 0; i < out.length; i++) {
    out[i] = (luma[i] / light[i] * mean).clamp(0.0, 255.0);
  }
  return out;
}

/// flat_edge: like flat, but the light is smoothed with a bilateral filter (3 passes), so hard
/// shadow edges stay in the light and get divided out. A real black/gray border can go too: judge by eye.
Float32List _flatEdge(Float32List luma, int w, int h) {
  final small = _shrink(luma, w, h, 256);
  const radius = 4; // 9 x 9 window
  const sigmaSpace = 15.0;
  const sigmaColor = 40.0;
  final space = List<double>.generate(
      (2 * radius + 1) * (2 * radius + 1),
      (i) {
        final dy = i ~/ (2 * radius + 1) - radius;
        final dx = i % (2 * radius + 1) - radius;
        return math.exp(-(dx * dx + dy * dy) / (2 * sigmaSpace * sigmaSpace));
      });
  final colour = List<double>.generate(256, (d) => math.exp(-(d * d) / (2 * sigmaColor * sigmaColor)));
  var data = small.data;
  for (var pass = 0; pass < 3; pass++) {
    final next = Float32List(data.length);
    for (var y = 0; y < small.h; y++) {
      for (var x = 0; x < small.w; x++) {
        final centre = data[y * small.w + x];
        var sum = 0.0, weights = 0.0;
        for (var dy = -radius; dy <= radius; dy++) {
          final yy = (y + dy).clamp(0, small.h - 1);
          for (var dx = -radius; dx <= radius; dx++) {
            final xx = (x + dx).clamp(0, small.w - 1);
            final v = data[yy * small.w + xx];
            final wgt = space[(dy + radius) * (2 * radius + 1) + dx + radius] * colour[(v - centre).abs().round().clamp(0, 255)];
            sum += v * wgt;
            weights += wgt;
          }
        }
        next[y * small.w + x] = sum / weights;
      }
    }
    data = next;
  }
  data = _gaussBlur(data, small.w, small.h, math.max(small.w, small.h) * 0.04);
  final light = _stretchBack(_Small(data, small.w, small.h, small.k), w, h);
  return _divideLight(luma, light);
}

/// rolling_ball: the light under the part is estimated with a "ball" rolled under the brightness
/// (a grey opening: smallest value, then largest value, in a big window), then divided out.
/// The phone uses a square window instead of a round ball: close, not identical, to scikit-image.
Float32List _rollingBall(Float32List luma, int w, int h) {
  final small = _shrink(luma, w, h, 200);
  final radius = 30; // 15 percent of the long side, like radius 60 on 400 px in Python
  Float32List slide(Float32List src, bool horizontal, bool useMin) {
    final out = Float32List(src.length);
    for (var y = 0; y < small.h; y++) {
      for (var x = 0; x < small.w; x++) {
        var best = useMin ? double.infinity : double.negativeInfinity;
        for (var j = -radius; j <= radius; j++) {
          final xx = horizontal ? (x + j).clamp(0, small.w - 1) : x;
          final yy = horizontal ? y : (y + j).clamp(0, small.h - 1);
          final v = src[yy * small.w + xx];
          if (useMin ? v < best : v > best) best = v;
        }
        out[y * small.w + x] = best;
      }
    }
    return out;
  }

  var data = slide(slide(small.data, true, true), false, true); // erode
  data = slide(slide(data, true, false), false, false); // dilate
  data = _gaussBlur(data, small.w, small.h, 3.0);
  final light = _stretchBack(_Small(data, small.w, small.h, small.k), w, h);
  return _divideLight(luma, light);
}

/// homomorphic: in the log picture the slow light is damped (x0.5) and the detail kept (x1.5).
/// Python does it with an FFT mask; this is the same thing with a Gaussian blur (about 3 px).
Float32List _homomorphic(Float32List luma, int w, int h) {
  final logL = Float32List(luma.length);
  for (var i = 0; i < logL.length; i++) {
    logL[i] = math.log(luma[i] + 1.0);
  }
  final low = _gaussBlur(logL, w, h, 1.0 / (2 * math.pi * 0.05));
  final out = Float32List(luma.length);
  for (var i = 0; i < out.length; i++) {
    out[i] = math.exp(0.5 * low[i] + 1.5 * (logL[i] - low[i])) - 1.0;
  }
  // stretch between the 1st and 99th percentile
  final sorted = List<double>.generate(out.length ~/ 10 + 1, (i) => out[math.min(i * 10, out.length - 1)])..sort();
  final lo = sorted[(sorted.length * 0.01).floor()];
  final hi = sorted[math.min(sorted.length - 1, (sorted.length * 0.99).floor())];
  final range = math.max(hi - lo, 1e-6);
  for (var i = 0; i < out.length; i++) {
    out[i] = ((out[i] - lo) / range * 255.0).clamp(0.0, 255.0);
  }
  return out;
}

// ---------- black-and-white versions ----------

/// A gray picture (r = g = b) from one brightness value per pixel.
img.Image _grayImage(Float32List values, int w, int h) {
  final out = img.Image(width: w, height: h, numChannels: 3);
  for (var y = 0; y < h; y++) {
    for (var x = 0; x < w; x++) {
      final v = values[y * w + x].clamp(0, 255).round();
      out.setPixelRgb(x, y, v, v, v);
    }
  }
  return out;
}

/// One colour channel (0 = red, 1 = green, 2 = blue) or the brightest of the three (3 = value).
Float32List _channel(img.Image src, int which) {
  final out = Float32List(src.width * src.height);
  var i = 0;
  for (final p in src) {
    if (which == 0) {
      out[i] = p.r.toDouble();
    } else if (which == 1) {
      out[i] = p.g.toDouble();
    } else if (which == 2) {
      out[i] = p.b.toDouble();
    } else {
      out[i] = math.max(p.r, math.max(p.g, p.b)).toDouble();
    }
    i++;
  }
  return out;
}

/// Black / white with the Otsu threshold (the same idea as bw in lighting_test.py).
Float32List _otsu(Float32List luma) {
  final hist = List<double>.filled(256, 0);
  for (final v in luma) {
    hist[v.round().clamp(0, 255)] += 1;
  }
  final total = luma.length;
  var sumAll = 0.0;
  for (var i = 0; i < 256; i++) {
    sumAll += i * hist[i];
  }
  var sumBack = 0.0, weightBack = 0.0, bestVar = -1.0;
  var threshold = 128;
  for (var t = 0; t < 256; t++) {
    weightBack += hist[t];
    if (weightBack == 0) continue;
    final weightFront = total - weightBack;
    if (weightFront == 0) break;
    sumBack += t * hist[t];
    final meanBack = sumBack / weightBack;
    final meanFront = (sumAll - sumBack) / weightFront;
    final between = weightBack * weightFront * (meanBack - meanFront) * (meanBack - meanFront);
    if (between > bestVar) {
      bestVar = between;
      threshold = t;
    }
  }
  final out = Float32List(luma.length);
  for (var i = 0; i < out.length; i++) {
    out[i] = luma[i] > threshold ? 255.0 : 0.0;
  }
  return out;
}

/// Gray picture stretched from the darkest 2 percent to the brightest 2 percent.
Float32List _stretch(Float32List luma) {
  final hist = List<int>.filled(256, 0);
  for (final v in luma) {
    hist[v.round().clamp(0, 255)]++;
  }
  int at(double fraction) {
    final goal = luma.length * fraction;
    var run = 0;
    for (var i = 0; i < 256; i++) {
      run += hist[i];
      if (run >= goal) return i;
    }
    return 255;
  }

  final low = at(0.02).toDouble();
  final high = at(0.98).toDouble();
  final range = math.max(high - low, 1.0);
  final out = Float32List(luma.length);
  for (var i = 0; i < out.length; i++) {
    out[i] = ((luma[i] - low) / range * 255.0).clamp(0.0, 255.0);
  }
  return out;
}

/// Applies one filter (by name from allLightFilters) to a picture.
img.Image applyLightFilter(img.Image src, String name) {
  final w0 = src.width;
  final h0 = src.height;
  // <fix>_bw = the colour fix first, then turned into a black-and-white picture
  if (name.endsWith('_bw') && name != 'bw') {
    final fixed = applyLightFilter(src, name.substring(0, name.length - 3));
    return _grayImage(_luma(fixed), w0, h0);
  }
  switch (name) {
    case 'gray':
      return _grayImage(_luma(src), w0, h0);
    case 'bw':
      return _grayImage(_otsu(_luma(src)), w0, h0);
    case 'red_ch':
      return _grayImage(_channel(src, 0), w0, h0);
    case 'green_ch':
      return _grayImage(_channel(src, 1), w0, h0);
    case 'blue_ch':
      return _grayImage(_channel(src, 2), w0, h0);
    case 'value':
      return _grayImage(_channel(src, 3), w0, h0);
    case 'stretch':
      return _grayImage(_stretch(_luma(src)), w0, h0);
    case 'gray_clahe':
      return _grayImage(_clahe(_luma(src), w0, h0), w0, h0);
    case 'gray_flat':
      return flatFilterExact(_grayImage(_luma(src), w0, h0));
    case 'gray_flat_clahe':
      final flatGray = flatFilterExact(_grayImage(_luma(src), w0, h0));
      return _grayImage(_clahe(_luma(flatGray), w0, h0), w0, h0);
  }
  if (name == 'flat') return flatFilterExact(src);
  if (name == 'gray_world') return _grayWorld(src);
  final w = src.width;
  final h = src.height;
  final luma = _luma(src);
  Float32List newLuma;
  switch (name) {
    case 'gamma':
      newLuma = _gamma(luma);
      break;
    case 'clahe':
      newLuma = _clahe(luma, w, h);
      break;
    case 'retinex':
      newLuma = _retinex(luma, w, h);
      break;
    case 'sk_clahe':
      // scikit-image's CLAHE: tiles of (long side / 8) pixels, a looser clip limit than OpenCV's
      final tile = math.max(1, math.max(w, h) ~/ 8);
      newLuma = _clahe(luma, w, h, tilesX: (w / tile).ceil(), tilesY: (h / tile).ceil(), clipFactor: 5.12);
      break;
    case 'rolling_ball':
      newLuma = _rollingBall(luma, w, h);
      break;
    case 'homomorphic':
      newLuma = _homomorphic(luma, w, h);
      break;
    case 'flat_edge':
      newLuma = _flatEdge(luma, w, h);
      break;
    case 'flash_fix':
      newLuma = _flashFix(luma, w, h);
      break;
    case 'shadow_lift':
      newLuma = _shadowLift(luma, w, h);
      break;
    case 'light_balance':
      newLuma = _lightBalance(luma, w, h);
      break;
    default:
      return src;
  }
  return _applyLuma(src, luma, newLuma);
}

/// Runs on a background isolate: [jpg bytes, filter name] in, filtered jpg bytes out (full size).
Uint8List _filterBytes(List<Object> args) {
  final bytes = args[0] as Uint8List;
  final name = args[1] as String;
  final decoded = img.decodeImage(bytes);
  if (decoded == null) return bytes;
  final fixed = applyLightFilter(img.bakeOrientation(decoded), name);
  return Uint8List.fromList(img.encodeJpg(fixed, quality: 92));
}

Future<Uint8List> makeFilteredJpg(Uint8List bytes, String name) => compute(_filterBytes, <Object>[bytes, name]);
