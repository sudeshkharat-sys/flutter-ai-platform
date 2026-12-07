import 'dart:math' as math;
import 'dart:typed_data';

import 'package:flutter/foundation.dart';
import 'package:image/image.dart' as img;

// ---------------------------------------------------------------------------------------------
// "flat" light filter. Same steps as make_flat() in lighting_test/lighting_test.py (OpenCV):
//   1. photo -> LAB (8 bit), keep only the L (lightness) channel for the change
//   2. light = L blurred with a Gaussian, sigma = longest side / 6
//   3. new L = L / light * (average of light)
//   4. LAB -> photo, with the ORIGINAL a and b (colours are not touched)
// The blur is done on a small copy (about 256 px) and stretched back: same result, much faster.
// Checked against the Python version, see lighting_test/FLAT_CHECK.md.
// ---------------------------------------------------------------------------------------------
const double _flatXn = 0.950456;
const double _flatZn = 1.088754;

final Float64List _flatLin = () {
  final t = Float64List(256);
  for (var i = 0; i < 256; i++) {
    final v = i / 255.0;
    t[i] = v <= 0.04045 ? v / 12.92 : math.pow((v + 0.055) / 1.055, 2.4).toDouble();
  }
  return t;
}();

double _flatF(double t) => t > 0.008856 ? math.pow(t, 1.0 / 3.0).toDouble() : 7.787 * t + 16.0 / 116.0;

double _flatInv(double t) => t > 0.206893 ? t * t * t : (t - 16.0 / 116.0) / 7.787;

int _flatRound8(double v) {
  final r = (v + 0.5).floor();
  return r < 0 ? 0 : (r > 255 ? 255 : r);
}

int _flatEncode(double v) {
  if (v < 0) v = 0;
  if (v > 1) v = 1;
  final e = v <= 0.0031308 ? 12.92 * v : 1.055 * math.pow(v, 1.0 / 2.4).toDouble() - 0.055;
  return _flatRound8(e * 255.0);
}

int _flatReflect(int i, int n) {
  if (n == 1) return 0;
  while (i < 0 || i >= n) {
    if (i < 0) i = -i;
    if (i >= n) i = 2 * (n - 1) - i;
  }
  return i;
}

/// Gaussian blur along one direction, edges mirrored (same as OpenCV's default).
Float64List _flatBlur(Float64List src, int w, int h, Float64List kernel, int rad, bool horizontal) {
  final out = Float64List(w * h);
  for (var y = 0; y < h; y++) {
    for (var x = 0; x < w; x++) {
      double sum = 0;
      for (var k = -rad; k <= rad; k++) {
        final sx = horizontal ? _flatReflect(x + k, w) : x;
        final sy = horizontal ? y : _flatReflect(y + k, h);
        sum += kernel[k + rad] * src[sy * w + sx];
      }
      out[y * w + x] = sum;
    }
  }
  return out;
}

/// The flat filter. Picture in, picture out (same size).
img.Image flatFilterExact(img.Image src) {
  final w = src.width;
  final h = src.height;
  final n = w * h;
  final rgb = src.getBytes(order: img.ChannelOrder.rgb);

  // 1. LAB, 8 bit
  final l8 = Uint8List(n);
  final a8 = Uint8List(n);
  final b8 = Uint8List(n);
  for (var i = 0; i < n; i++) {
    final r = _flatLin[rgb[3 * i]];
    final g = _flatLin[rgb[3 * i + 1]];
    final b = _flatLin[rgb[3 * i + 2]];
    final x = (0.412453 * r + 0.357580 * g + 0.180423 * b) / _flatXn;
    final y = 0.212671 * r + 0.715160 * g + 0.072169 * b;
    final z = (0.019334 * r + 0.119193 * g + 0.950227 * b) / _flatZn;
    final fx = _flatF(x);
    final fy = _flatF(y);
    final fz = _flatF(z);
    final lightness = y > 0.008856 ? 116.0 * fy - 16.0 : 903.3 * y;
    l8[i] = _flatRound8(lightness * 255.0 / 100.0);
    a8[i] = _flatRound8(500.0 * (fx - fy) + 128.0);
    b8[i] = _flatRound8(200.0 * (fy - fz) + 128.0);
  }

  // 2. the light: small copy of L (block average), Gaussian blur, stretched back
  final longSide = w > h ? w : h;
  final k = longSide ~/ 256 < 1 ? 1 : longSide ~/ 256;
  final sw = (w + k - 1) ~/ k;
  final sh = (h + k - 1) ~/ k;
  var small = Float64List(sw * sh);
  final count = Float64List(sw * sh);
  for (var y = 0; y < h; y++) {
    for (var x = 0; x < w; x++) {
      final s = (y ~/ k) * sw + (x ~/ k);
      small[s] += l8[y * w + x];
      count[s] += 1;
    }
  }
  for (var i = 0; i < small.length; i++) {
    small[i] /= count[i];
  }
  final sigma = longSide / 6.0 / k;
  final rad = (3 * sigma).ceil();
  final kernel = Float64List(2 * rad + 1);
  double ksum = 0;
  for (var i = -rad; i <= rad; i++) {
    final v = math.exp(-(i * i) / (2 * sigma * sigma));
    kernel[i + rad] = v;
    ksum += v;
  }
  for (var i = 0; i < kernel.length; i++) {
    kernel[i] /= ksum;
  }
  small = _flatBlur(_flatBlur(small, sw, sh, kernel, rad, true), sw, sh, kernel, rad, false);

  // bilinear stretch back to full size (pixel centres)
  final light = Float32List(n);
  double lightSum = 0;
  for (var y = 0; y < h; y++) {
    double fy = (y + 0.5) / k - 0.5;
    if (fy < 0) fy = 0;
    if (fy > sh - 1) fy = (sh - 1).toDouble();
    final y0 = fy.floor();
    final y1 = y0 + 1 > sh - 1 ? sh - 1 : y0 + 1;
    final wy = fy - y0;
    for (var x = 0; x < w; x++) {
      double fx = (x + 0.5) / k - 0.5;
      if (fx < 0) fx = 0;
      if (fx > sw - 1) fx = (sw - 1).toDouble();
      final x0 = fx.floor();
      final x1 = x0 + 1 > sw - 1 ? sw - 1 : x0 + 1;
      final wx = fx - x0;
      double v = small[y0 * sw + x0] * (1 - wy) * (1 - wx) +
          small[y0 * sw + x1] * (1 - wy) * wx +
          small[y1 * sw + x0] * wy * (1 - wx) +
          small[y1 * sw + x1] * wy * wx;
      if (v < 1.0) v = 1.0;
      light[y * w + x] = v;
      lightSum += v;
    }
  }
  final mean = lightSum / n;

  // 3 + 4. new L, then back to RGB with the original a and b
  final out = Uint8List(n * 3);
  for (var i = 0; i < n; i++) {
    var nl = l8[i] / light[i] * mean;
    if (nl < 0) nl = 0;
    if (nl > 255) nl = 255;
    final lightness = nl.toInt() * 100.0 / 255.0; // toInt cuts the decimals, same as numpy astype
    final a = a8[i] - 128.0;
    final b = b8[i] - 128.0;
    final fy = lightness > 7.9996 ? (lightness + 16.0) / 116.0 : 7.787 * (lightness / 903.3) + 16.0 / 116.0;
    final fx = fy + a / 500.0;
    final fz = fy - b / 200.0;
    final xx = _flatInv(fx) * _flatXn;
    final yy = _flatInv(fy);
    final zz = _flatInv(fz) * _flatZn;
    out[3 * i] = _flatEncode(3.240479 * xx - 1.537150 * yy - 0.498535 * zz);
    out[3 * i + 1] = _flatEncode(-0.969256 * xx + 1.875991 * yy + 0.041556 * zz);
    out[3 * i + 2] = _flatEncode(0.055648 * xx - 0.204043 * yy + 1.057311 * zz);
  }
  return img.Image.fromBytes(width: w, height: h, bytes: out.buffer, numChannels: 3);
}

/// Runs on a background isolate: jpg bytes in, flat jpg bytes out (full size).
Uint8List _flatBytes(Uint8List bytes) {
  final decoded = img.decodeImage(bytes);
  if (decoded == null) return bytes;
  final fixed = flatFilterExact(img.bakeOrientation(decoded));
  return Uint8List.fromList(img.encodeJpg(fixed, quality: 92));
}

Future<Uint8List> makeFlatJpg(Uint8List bytes) => compute(_flatBytes, bytes);
