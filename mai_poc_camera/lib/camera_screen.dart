import 'dart:io';

import 'package:camera/camera.dart';
import 'package:flutter/material.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'common.dart';
import 'compare_screen.dart';
import 'gallery_screen.dart';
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
  List<String> _shown = ['flat_edge', 'gray_world']; // filters shown on the strip (chosen with the + button)
  int _max = 3;              // most filters the strip may show
  String _filter = 'normal'; // 'normal' = original only; or a name from newFilters / newBwFilters = also save a <name>_<filter>.jpg copy
  int _failsInRow = 0;       // pictures that failed one after another (burst stops after 3)
  File? _lastFile;
  String _lastFilter = 'normal'; // the filter the last picture was taken with

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _count = countPhotos(widget.folderPath);
    _loadShown();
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

  Future<void> _loadShown() async {
    final prefs = await SharedPreferences.getInstance();
    final saved = prefs.getStringList(shownFiltersKey);
    final max = prefs.getInt(maxFiltersKey) ?? 3;
    if (!mounted) return;
    setState(() {
      _max = max;
      if (saved != null) _shown = saved.where((f) => allLightFilters.contains(f)).toList();
    });
  }

  Future<void> _saveShown() async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.setStringList(shownFiltersKey, _shown);
    await prefs.setInt(maxFiltersKey, _max);
  }

  /// The + button: choose which filters appear above the shutter (at most _max).
  Future<void> _chooseFilters() async {
    var showBw = false;
    await showModalBottomSheet(
      context: context,
      isScrollControlled: true,
      builder: (sheetContext) => StatefulBuilder(builder: (context, setSheet) {
        void change(VoidCallback fn) {
          setState(fn);
          setSheet(() {});
          _saveShown();
        }
        final list = showBw ? newBwFilters : newFilters;
        return SafeArea(
          child: SizedBox(
            height: MediaQuery.of(context).size.height * 0.7,
            child: Column(children: [
              const Padding(
                padding: EdgeInsets.all(14),
                child: Text('Choose filters for the camera', style: TextStyle(fontSize: 17, fontWeight: FontWeight.bold)),
              ),
              Row(mainAxisAlignment: MainAxisAlignment.center, children: [
                const Text('Show on camera: max '),
                for (final n in [2, 3, 4])
                  Padding(
                    padding: const EdgeInsets.symmetric(horizontal: 4),
                    child: ChoiceChip(
                      label: Text('$n'),
                      selected: _max == n,
                      onSelected: (_) => change(() {
                        _max = n;
                        while (_shown.length > _max) {
                          _shown.removeAt(0);
                        }
                        if (_filter != 'normal' && !_shown.contains(_filter)) _filter = 'normal';
                      }),
                    ),
                  ),
              ]),
              Row(mainAxisAlignment: MainAxisAlignment.center, children: [
                ChoiceChip(label: const Text('Colour'), selected: !showBw, onSelected: (_) => setSheet(() => showBw = false)),
                const SizedBox(width: 8),
                ChoiceChip(label: const Text('Black & white'), selected: showBw, onSelected: (_) => setSheet(() => showBw = true)),
              ]),
              Expanded(
                child: ListView(children: [
                  for (final f in list)
                    CheckboxListTile(
                      title: Text(f.replaceAll('_', ' ')),
                      value: _shown.contains(f),
                      onChanged: (on) => change(() {
                        if (on == true) {
                          _shown.add(f);
                          while (_shown.length > _max) {
                            _shown.removeAt(0); // the oldest choice makes room
                          }
                        } else {
                          _shown.remove(f);
                          if (_filter == f) _filter = 'normal';
                        }
                      }),
                    ),
                ]),
              ),
              Padding(
                padding: const EdgeInsets.all(12),
                child: SizedBox(
                  width: double.infinity,
                  child: FilledButton(onPressed: () => Navigator.pop(sheetContext), child: const Text('Done')),
                ),
              ),
            ]),
          ),
        );
      }),
    );
  }

  /// Gallery icon: open this folder's pictures to look at them or delete some by hand.
  Future<void> _openGallery() async {
    await Navigator.push(
      context,
      MaterialPageRoute(builder: (_) => GalleryScreen(folderName: widget.folderName, folderPath: widget.folderPath)),
    );
    if (!mounted) return;
    final last = _lastFile;
    setState(() {
      _count = countPhotos(widget.folderPath);
      if (last != null && !last.existsSync()) _lastFile = null;
    });
  }

  /// Small picture at the right of the shutter: opens the last picture, original and fixed side by side.
  Future<void> _openCompare() async {
    final file = _lastFile;
    if (file == null) return;
    final fixed = _lastFilter == 'normal' ? null : File(filterCopyPath(widget.folderPath, file.path, _lastFilter));
    await Navigator.push(
      context,
      MaterialPageRoute(builder: (_) => CompareScreen(original: file, fixed: fixed, filterName: _lastFilter)),
    );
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
    final target = File('${originalDirPath(widget.folderPath)}/${widget.folderName}_${_stamp()}.jpg');
    try {
      await target.parent.create(recursive: true);
      try {
        await File(tempPath).rename(target.path);
      } catch (_) {
        // rename does not work between different storage areas: copy then delete
        await File(tempPath).copy(target.path);
        await File(tempPath).delete();
      }
      final usedFilter = _filter;
      if (usedFilter != 'normal') await _saveFilterCopy(target, usedFilter);
      if (!mounted) return;
      setState(() {
        _lastFile = target;
        _lastFilter = usedFilter;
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
      final copy = File(filterCopyPath(widget.folderPath, original.path, filter));
      await copy.parent.create(recursive: true);
      await copy.writeAsBytes(fixed);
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
        final copy = File(filterCopyPath(widget.folderPath, file.path, f));
        if (await copy.exists()) await copy.delete();
        final oldCopy = File(file.path.replaceAll(RegExp(r'\.jpg$'), '_$f.jpg')); // older layout
        if (await oldCopy.exists()) await oldCopy.delete();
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
              // filter strip: Normal + the filters chosen with the + button
              // The chips slide left/right when there are many; the + button stays pinned
              // at the right, so filters can always be added or removed.
              Row(children: [
                Expanded(
                  child: SingleChildScrollView(
                    scrollDirection: Axis.horizontal,
                    padding: const EdgeInsets.symmetric(horizontal: 8),
                    child: Row(children: [
                      for (final f in ['normal', ..._shown])
                        Padding(
                          padding: const EdgeInsets.symmetric(horizontal: 4),
                          child: ChoiceChip(
                            label: Text(f.replaceAll('_', ' ')),
                            selected: _filter == f,
                            selectedColor: Colors.yellowAccent,
                            onSelected: (_) => setState(() => _filter = f),
                          ),
                        ),
                    ]),
                  ),
                ),
                IconButton(
                  tooltip: 'Add or remove filters',
                  icon: const Icon(Icons.add_circle_outline, color: Colors.white, size: 32),
                  onPressed: _chooseFilters,
                ),
              ]),
              const SizedBox(height: 8),
              Row(mainAxisAlignment: MainAxisAlignment.spaceEvenly, children: [
                SizedBox(
                  width: 96,
                  child: Row(children: [
                    IconButton(
                      tooltip: 'Open gallery of this folder',
                      icon: const Icon(Icons.photo_library, color: Colors.white, size: 30),
                      onPressed: _openGallery,
                    ),
                    IconButton(
                      tooltip: 'Delete last picture',
                      icon: Icon(Icons.undo, color: _lastFile == null ? Colors.white24 : Colors.white, size: 30),
                      onPressed: _lastFile == null ? null : _deleteLast,
                    ),
                  ]),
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
                SizedBox(
                  width: 96,
                  child: Align(
                    alignment: Alignment.centerRight,
                    child: GestureDetector(
                      onTap: _lastFile == null ? null : _openCompare,
                      child: Container(
                        width: 52,
                        height: 68,
                        margin: const EdgeInsets.only(right: 8),
                        decoration: BoxDecoration(
                          color: Colors.white10,
                          borderRadius: BorderRadius.circular(6),
                          border: Border.all(color: _lastFile == null ? Colors.white24 : Colors.white, width: 2),
                        ),
                        clipBehavior: Clip.antiAlias,
                        child: _lastFile == null
                            ? const Icon(Icons.image_outlined, color: Colors.white24)
                            : Image.file(_lastFile!, fit: BoxFit.cover, cacheWidth: 200,
                                errorBuilder: (_, __, ___) => const Icon(Icons.broken_image, color: Colors.white54)),
                      ),
                    ),
                  ),
                ),
              ]),
              ]),
            ),
          ),
        ),
      ]),
    );
  }
}
