import 'dart:io';

import 'package:camera/camera.dart';
import 'package:flutter/material.dart';

import 'common.dart';
import 'light_filters.dart';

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
  bool _saving = false;      // true while the camera is taking a picture
  bool _bursting = false;    // true while the shutter is held (fast continuous pictures)
  bool _flashOn = false;     // flash is OFF by default: flash is what changes black into gray
  bool _locked = false;      // exposure + focus locked, so every picture is lit the same way
  bool _blink = false;
  String _group = 'new';     // which filter group the strip shows: 'colour' (earlier, colours kept), 'new' (newer fixes) or 'bw' (black and white)
  String _filter = 'normal'; // 'normal' = original only; or a name from lightFilters = also save a <name>_<filter>.jpg copy
  int _failsInRow = 0;       // pictures that failed one after another (burst stops after 3)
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

  /// Takes ONE picture. Returns false if the camera was not ready.
  /// The saving into the folder runs in the background, so the next picture can start at once.
  Future<bool> _shoot() async {
    final controller = _controller;
    if (controller == null || !controller.value.isInitialized || _saving) return false;
    setState(() => _saving = true);
    XFile shot;
    try {
      // time limit: with flash the camera can hang, so we do not wait forever
      shot = await controller.takePicture().timeout(const Duration(seconds: 6));
    } catch (e) {
      _failsInRow++;
      if (mounted) {
        setState(() => _saving = false);
        // show the message once, not for every failed picture of a burst
        if (_failsInRow == 1) {
          ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('Could not take picture: $e')));
        }
      }
      return false;
    }
    _failsInRow = 0;
    if (mounted) setState(() => _saving = false);
    _saveInBackground(shot.path);
    return true;
  }

  Future<void> _saveInBackground(String tempPath) async {
    final target = File('${widget.folderPath}/${widget.folderName}_${_stamp()}.jpg');
    try {
      try {
        await File(tempPath).rename(target.path);
      } catch (_) {
        // rename does not work between different storage areas: copy then delete
        await File(tempPath).copy(target.path);
        await File(tempPath).delete();
      }
      if (_filter != 'normal') await _saveFilterCopy(target, _filter);
      if (!mounted) return;
      setState(() {
        _lastFile = target;
        _count++;
      });
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('Could not save: $e')));
      }
    }
  }

  /// Saves <name>_<filter>.jpg next to the picture (the original stays as it is).
  Future<void> _saveFilterCopy(File original, String filter) async {
    try {
      final fixed = await makeFilteredJpg(await original.readAsBytes(), filter);
      final path = original.path.replaceAll(RegExp(r'\.jpg$'), '_$filter.jpg');
      await File(path).writeAsBytes(fixed);
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('Could not make $filter copy: $e')));
      }
    }
  }

  /// Tap = one picture.
  Future<void> _takeOne() async {
    final ok = await _shoot();
    if (!ok || !mounted) return;
    setState(() => _blink = true);
    Future.delayed(const Duration(milliseconds: 120), () {
      if (mounted) setState(() => _blink = false);
    });
  }

  /// Hold = keep taking pictures until the finger is lifted.
  Future<void> _startBurst() async {
    if (_bursting) return;
    setState(() => _bursting = true);
    while (_bursting && mounted) {
      final ok = await _shoot();
      if (!ok) {
        if (_failsInRow >= 3) break; // camera keeps failing: stop instead of looping forever
        await Future.delayed(const Duration(milliseconds: 100)); // camera busy: wait a little
      }
    }
    if (mounted) setState(() => _bursting = false);
  }

  void _stopBurst() {
    if (mounted) setState(() => _bursting = false);
  }

  Future<void> _deleteLast() async {
    final file = _lastFile;
    if (file == null) return;
    try {
      if (await file.exists()) await file.delete();
      for (final f in allLightFilters) {
        final copy = File(file.path.replaceAll(RegExp(r'\.jpg$'), '_$f.jpg'));
        if (await copy.exists()) await copy.delete();
      }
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
      if (_locked) await _applyLock(true); // lock rule depends on flash, so apply it again
    } catch (_) {}
  }

  Future<void> _applyLock(bool lock) async {
    final controller = _controller;
    if (controller == null) return;
    try {
      // With flash ON the exposure must stay auto: the camera needs it to fire the flash
      // for every picture. If it is locked, the pictures after the first one fail.
      final lockExposure = lock && !_flashOn;
      await controller.setExposureMode(lockExposure ? ExposureMode.locked : ExposureMode.auto);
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
                tooltip: 'Lock focus (and exposure when flash is off)',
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
              padding: const EdgeInsets.symmetric(vertical: 10),
              child: Column(mainAxisSize: MainAxisSize.min, children: [
              // filter strip, like a normal camera app: pick the filter just above the shutter
              // two groups, so colour-kept fixes and black-and-white versions are never mixed up
              Row(mainAxisAlignment: MainAxisAlignment.center, children: [
                for (final g in const ['colour', 'new', 'bw'])
                  Padding(
                    padding: const EdgeInsets.symmetric(horizontal: 4),
                    child: ChoiceChip(
                      label: Text(g == 'colour' ? 'Colour kept' : (g == 'new' ? 'New fixes' : 'Black & white')),
                      selected: _group == g,
                      selectedColor: Colors.lightBlueAccent,
                      onSelected: (_) => setState(() {
                        _group = g;
                        _filter = 'normal'; // a filter of the other group is not valid here
                      }),
                    ),
                  ),
              ]),
              SingleChildScrollView(
                scrollDirection: Axis.horizontal,
                child: Row(children: [
                  for (final f in ['normal', ...(_group == 'colour' ? lightFilters : (_group == 'new' ? newFilters : blackWhiteFilters))])
                    Padding(
                      padding: const EdgeInsets.symmetric(horizontal: 6),
                      child: ChoiceChip(
                        label: Text(f.replaceAll('_', ' ')),
                        selected: _filter == f,
                        selectedColor: Colors.yellowAccent,
                        onSelected: (_) => setState(() => _filter = f),
                      ),
                    ),
                ]),
              ),
              const SizedBox(height: 8),
              Row(mainAxisAlignment: MainAxisAlignment.spaceEvenly, children: [
                SizedBox(
                  width: 72,
                  child: IconButton(
                    tooltip: 'Delete last picture',
                    icon: Icon(Icons.undo, color: _lastFile == null ? Colors.white24 : Colors.white, size: 30),
                    onPressed: _lastFile == null ? null : _deleteLast,
                  ),
                ),
                Column(mainAxisSize: MainAxisSize.min, children: [
                  GestureDetector(
                    onTap: _takeOne,
                    onLongPressStart: (_) => _startBurst(),
                    onLongPressEnd: (_) => _stopBurst(),
                    onLongPressCancel: _stopBurst,
                    child: Container(
                      width: _bursting ? 90 : 78,
                      height: _bursting ? 90 : 78,
                      decoration: BoxDecoration(
                        shape: BoxShape.circle,
                        color: _bursting ? Colors.orange : red,
                        border: Border.all(color: Colors.white, width: 4),
                      ),
                      child: Icon(_bursting ? Icons.burst_mode : Icons.photo_camera, color: Colors.white, size: 34),
                    ),
                  ),
                  const SizedBox(height: 4),
                  Text(
                    _bursting ? 'FAST MODE...' : 'tap = 1   |   hold = fast',
                    style: const TextStyle(color: Colors.white70, fontSize: 11),
                  ),
                ]),
                const SizedBox(width: 72),
              ]),
              ]),
            ),
          ),
        ),
      ]),
    );
  }
}
