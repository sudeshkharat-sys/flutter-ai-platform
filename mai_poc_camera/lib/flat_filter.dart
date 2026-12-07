import 'dart:typed_data';

import 'package:flutter/foundation.dart';
import 'package:image/image.dart' as img;

/// "Flat" light filter (same idea as lighting_test.py make_flat):
/// the very blurred photo is the light, so we divide the light out.
/// Dark and bright patches become even.
img.Image applyFlat(img.Image src) {
  // the light = tiny blurred copy, made big again
  final small = src.width >= src.height ? img.copyResize(src, width: 32) : img.copyResize(src, height: 32);
  final blurred = img.gaussianBlur(small, radius: 5);
  double sum = 0;
  for (final p in blurred) {
    sum += img.getLuminance(p);
  }
  final mean = sum / (blurred.width * blurred.height);
  final light = img.copyResize(blurred,
      width: src.width, height: src.height, interpolation: img.Interpolation.linear);
  for (final p in src) {
    final l = img.getLuminance(light.getPixel(p.x, p.y));
    final factor = mean / (l < 1 ? 1 : l);
    p.r = (p.r * factor).clamp(0, 255);
    p.g = (p.g * factor).clamp(0, 255);
    p.b = (p.b * factor).clamp(0, 255);
  }
  return src;
}

/// Runs on a background isolate: jpg bytes in, flat jpg bytes out.
Uint8List _flatBytes(Uint8List bytes) {
  final decoded = img.decodeImage(bytes);
  if (decoded == null) return bytes;
  final fixed = applyFlat(img.bakeOrientation(decoded));
  return Uint8List.fromList(img.encodeJpg(fixed, quality: 92));
}

Future<Uint8List> makeFlatJpg(Uint8List bytes) => compute(_flatBytes, bytes);
