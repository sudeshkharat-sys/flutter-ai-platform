import 'dart:io';

import 'package:flutter/material.dart';

/// Shows the last picture: the original on the left and the fixed (filtered) copy on the right,
/// side by side. Each one is shown whole (BoxFit.contain, nothing is cut off); pinch to zoom.
class CompareScreen extends StatelessWidget {
  final File original;
  final File? fixed;        // null = the picture was taken with "normal" (no fixed copy)
  final String filterName;

  const CompareScreen({super.key, required this.original, required this.fixed, required this.filterName});

  Widget _panel(String title, File? file) {
    return Expanded(
      child: Column(children: [
        Padding(
          padding: const EdgeInsets.symmetric(vertical: 6),
          child: Text(title, style: const TextStyle(color: Colors.white, fontWeight: FontWeight.bold)),
        ),
        Expanded(
          child: file == null || !file.existsSync()
              ? const Center(
                  child: Padding(
                    padding: EdgeInsets.all(12),
                    child: Text('No fixed copy\n(taken with Normal)',
                        textAlign: TextAlign.center, style: TextStyle(color: Colors.white54)),
                  ),
                )
              : InteractiveViewer(
                  child: Image.file(file, fit: BoxFit.contain, width: double.infinity, height: double.infinity),
                ),
        ),
      ]),
    );
  }

  @override
  Widget build(BuildContext context) {
    final fixedTitle = filterName == 'normal' ? 'Fixed' : 'Fixed: ${filterName.replaceAll('_', ' ')}';
    return Scaffold(
      backgroundColor: Colors.black,
      appBar: AppBar(
        backgroundColor: Colors.black,
        foregroundColor: Colors.white,
        title: const Text('Last picture'),
      ),
      body: SafeArea(
        child: Row(children: [
          _panel('Original', original),
          const VerticalDivider(width: 2, color: Colors.white24),
          _panel(fixedTitle, fixed),
        ]),
      ),
    );
  }
}
