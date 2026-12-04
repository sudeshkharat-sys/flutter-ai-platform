import 'dart:io';

import 'package:camera/camera.dart';
import 'package:flutter/material.dart';

import 'common.dart';

/// Camera screen: every picture is saved straight into the chosen folder.
class CameraScreen extends StatefulWidget {
  final String folderName;
  final String folderPath;

  const CameraScreen({super.key, required this.folderName, required this.folderPath});

  @override
  State<CameraScreen> createState() => _CameraScreenState();
}

class _CameraScreenState extends State<CameraScreen> with WidgetsBindingObserver {
  CameraController? _controller;
  String _error = '';
  int _count = 0;
  bool _saving = false;
  bool _flashOn = false;     // flash is OFF by default: flash is what changes black into gray
  bool _locked = false;      // exposure + focus locked, so every picture is lit the same way
  bool _blink = false;
  File? _lastFile;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _count = countPhotos(widget.folderPath);
    _startCamera();
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _controller?.dispose();
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    final controller = _controller;
    if (state == AppLifecycleState.inactive) {
      if (controller != null) {
        setState(() => _controller = null);
        controller.dispose();
      }
    } else if (state == AppLifecycleState.resumed) {
      if (_controller == null) _startCamera();
    }
  }

  Future<void> _startCamera() async {
    try {
      final cameras = await availableCameras();
      if (cameras.isEmpty) {
        setState(() => _error = 'No camera found');
        return;
      }
      final back = cameras.firstWhere(
        (c) => c.lensDirection == CameraLensDirection.back,
        orElse: () => cameras.first,
      );
      final controller = CameraController(
        back,
        ResolutionPreset.veryHigh,
        enableAudio: false,
        imageFormatGroup: ImageFormatGroup.jpeg,
      );
      await controller.initialize();
      await controller.setFlashMode(_flashOn ? FlashMode.always : FlashMode.off);
      if (!mounted) {
        await controller.dispose();
        return;
      }
      setState(() => _controller = controller);
      if (_locked) {
        await _applyLock(true);
      }
    } catch (e) {
      if (mounted) setState(() => _error = 'Camera error: $e');
    }
  }

  String _two(int n) => n.toString().padLeft(2, '0');

  String _stamp() {
    final t = DateTime.now();
    final ms = t.millisecond.toString().padLeft(3, '0');
    return '${t.year}${_two(t.month)}${_two(t.day)}_${_two(t.hour)}${_two(t.minute)}${_two(t.second)}_$ms';
  }

  Future<void> _takePhoto() async {
    final controller = _controller;
    if (controller == null || !controller.value.isInitialized || _saving) return;
    setState(() => _saving = true);
    try {
      final shot = await controller.takePicture();
      final target = File('${widget.folderPath}/${widget.folderName}_${_stamp()}.jpg');
      await File(shot.path).copy(target.path);
      await File(shot.path).delete();
      if (!mounted) return;
      setState(() {
        _lastFile = target;
        _count = countPhotos(widget.folderPath);
        _blink = true;
      });
      Future.delayed(const Duration(milliseconds: 120), () {
        if (mounted) setState(() => _blink = false);
      });
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('Could not save: $e')));
      }
    } finally {
      if (mounted) setState(() => _saving = false);
    }
  }

  Future<void> _deleteLast() async {
    final file = _lastFile;
    if (file == null) return;
    try {
      if (await file.exists()) await file.delete();
    } catch (_) {}
    if (!mounted) return;
    setState(() {
      _lastFile = null;
      _count = countPhotos(widget.folderPath);
    });
    ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Last picture deleted')));
  }

  Future<void> _toggleFlash() async {
    final controller = _controller;
    if (controller == null) return;
    final next = !_flashOn;
    try {
      await controller.setFlashMode(next ? FlashMode.always : FlashMode.off);
      setState(() => _flashOn = next);
    } catch (_) {}
  }

  Future<void> _applyLock(bool lock) async {
    final controller = _controller;
    if (controller == null) return;
    try {
      await controller.setExposureMode(lock ? ExposureMode.locked : ExposureMode.auto);
      await controller.setFocusMode(lock ? FocusMode.locked : FocusMode.auto);
    } catch (_) {}
  }

  Future<void> _toggleLock() async {
    final next = !_locked;
    await _applyLock(next);
    if (mounted) setState(() => _locked = next);
  }

  @override
  Widget build(BuildContext context) {
    const red = Color(maiRedValue);
    final controller = _controller;
    return Scaffold(
      backgroundColor: Colors.black,
      body: Stack(children: [
        Positioned.fill(
          child: _error.isNotEmpty
              ? Center(child: Padding(
                  padding: const EdgeInsets.all(24),
                  child: Text(_error, style: const TextStyle(color: Colors.white), textAlign: TextAlign.center)))
              : (controller == null || !controller.value.isInitialized)
                  ? const Center(child: CircularProgressIndicator(color: red))
                  : Center(child: CameraPreview(controller)),
        ),
        Positioned.fill(
          child: IgnorePointer(
            child: AnimatedOpacity(
              opacity: _blink ? 0.6 : 0,
              duration: const Duration(milliseconds: 100),
              child: Container(color: Colors.white),
            ),
          ),
        ),
        // top bar
        SafeArea(
          child: Container(
            color: Colors.black54,
            padding: const EdgeInsets.symmetric(horizontal: 4, vertical: 4),
            child: Row(children: [
              IconButton(
                icon: const Icon(Icons.arrow_back, color: Colors.white),
                onPressed: () => Navigator.pop(context),
              ),
              Expanded(
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Text(widget.folderName,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(color: Colors.white, fontWeight: FontWeight.bold, fontSize: 16)),
                  Text('$_count pictures', style: const TextStyle(color: Colors.white70, fontSize: 12)),
                ]),
              ),
              IconButton(
                tooltip: 'Lock exposure and focus',
                icon: Icon(_locked ? Icons.lock : Icons.lock_open, color: _locked ? Colors.yellowAccent : Colors.white),
                onPressed: _toggleLock,
              ),
              IconButton(
                tooltip: 'Flash',
                icon: Icon(_flashOn ? Icons.flash_on : Icons.flash_off, color: _flashOn ? Colors.yellowAccent : Colors.white),
                onPressed: _toggleFlash,
              ),
            ]),
          ),
        ),
        // bottom bar
        Align(
          alignment: Alignment.bottomCenter,
          child: SafeArea(
            child: Container(
              color: Colors.black54,
              padding: const EdgeInsets.symmetric(vertical: 14),
              child: Row(mainAxisAlignment: MainAxisAlignment.spaceEvenly, children: [
                SizedBox(
                  width: 72,
                  child: IconButton(
                    tooltip: 'Delete last picture',
                    icon: Icon(Icons.undo, color: _lastFile == null ? Colors.white24 : Colors.white, size: 30),
                    onPressed: _lastFile == null ? null : _deleteLast,
                  ),
                ),
                GestureDetector(
                  onTap: _takePhoto,
                  child: Container(
                    width: 78,
                    height: 78,
                    decoration: BoxDecoration(
                      shape: BoxShape.circle,
                      color: _saving ? Colors.grey : red,
                      border: Border.all(color: Colors.white, width: 4),
                    ),
                    child: const Icon(Icons.photo_camera, color: Colors.white, size: 34),
                  ),
                ),
                const SizedBox(width: 72),
              ]),
            ),
          ),
        ),
      ]),
    );
  }
}
