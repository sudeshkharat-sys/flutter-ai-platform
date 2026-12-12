import 'dart:io';
import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:image/image.dart' as img;
import 'package:image_picker/image_picker.dart';

import 'common.dart';
import 'light_filters.dart';

/// Shows the pictures of one folder inside the app.
/// Tap = open big, long press = select several, bin = delete for good.
class GalleryScreen extends StatefulWidget {
  final String folderName;
  final String folderPath;

  const GalleryScreen({super.key, required this.folderName, required this.folderPath});

  @override
  State<GalleryScreen> createState() => _GalleryScreenState();
}

class _GalleryScreenState extends State<GalleryScreen> {
  List<File> _files = [];
  final Set<String> _selected = {};
  String _busyText = '';   // not empty while uploaded photos are being saved / filtered

  @override
  void initState() {
    super.initState();
    _load();
  }

  void _load() {
    final dir = Directory(widget.folderPath);
    final list = <File>[];
    if (dir.existsSync()) {
      for (final item in dir.listSync()) {
        if (item is File && item.path.toLowerCase().endsWith('.jpg')) list.add(item);
      }
    }
    // newest first (the file name starts with the folder name and has the date and time)
    list.sort((a, b) => b.path.compareTo(a.path));
    setState(() => _files = list);
  }

  Future<bool> _confirm(String text) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('Delete?'),
        content: Text(text),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context, false), child: const Text('Cancel')),
          TextButton(onPressed: () => Navigator.pop(context, true), child: const Text('Delete')),
        ],
      ),
    );
    return ok == true;
  }

  Future<void> _deleteSelected() async {
    if (_selected.isEmpty) return;
    final ok = await _confirm('Delete ${_selected.length} picture(s) for good? This cannot be undone.');
    if (!ok) return;
    for (final path in _selected) {
      try {
        await File(path).delete();
      } catch (_) {}
    }
    _selected.clear();
    _load();
  }

  /// Asks which filter to apply to the photos that are about to be uploaded.
  /// Returns 'normal' (only save the original), a filter name, 'all_colour', 'all_new', 'all_bw' or 'all' (every group), null = cancel.
  Future<String?> _askFilter() {
    return showDialog<String>(
      context: context,
      builder: (context) => SimpleDialog(
        title: const Text('Upload photo'),
        children: [
          SimpleDialogOption(
            onPressed: () => Navigator.pop(context, 'normal'),
            child: const Text('Normal  (save the original only)'),
          ),
          const Padding(
            padding: EdgeInsets.fromLTRB(24, 8, 24, 4),
            child: Text('COLOUR KEPT (earlier)', style: TextStyle(fontWeight: FontWeight.bold, color: Colors.blueGrey)),
          ),
          for (final f in lightFilters)
            SimpleDialogOption(
              onPressed: () => Navigator.pop(context, f),
              child: Text('${f.replaceAll('_', ' ')}  (original + a _$f copy)'),
            ),
          SimpleDialogOption(
            onPressed: () => Navigator.pop(context, 'all_colour'),
            child: const Text('ALL colour-kept (earlier) filters'),
          ),
          const Padding(
            padding: EdgeInsets.fromLTRB(24, 8, 24, 4),
            child: Text('NEW FIXES', style: TextStyle(fontWeight: FontWeight.bold, color: Colors.blueGrey)),
          ),
          for (final f in newFilters)
            SimpleDialogOption(
              onPressed: () => Navigator.pop(context, f),
              child: Text('${f.replaceAll('_', ' ')}  (original + a _$f copy)'),
            ),
          SimpleDialogOption(
            onPressed: () => Navigator.pop(context, 'all_new'),
            child: const Text('ALL new fixes'),
          ),
          const Padding(
            padding: EdgeInsets.fromLTRB(24, 8, 24, 4),
            child: Text('BLACK & WHITE', style: TextStyle(fontWeight: FontWeight.bold, color: Colors.blueGrey)),
          ),
          for (final f in blackWhiteFilters)
            SimpleDialogOption(
              onPressed: () => Navigator.pop(context, f),
              child: Text('${f.replaceAll('_', ' ')}  (original + a _$f copy)'),
            ),
          SimpleDialogOption(
            onPressed: () => Navigator.pop(context, 'all_bw'),
            child: const Text('ALL black & white filters'),
          ),
          SimpleDialogOption(
            onPressed: () => Navigator.pop(context, 'all'),
            child: const Text('EVERYTHING  (all three groups, one copy per filter)'),
          ),
        ],
      ),
    );
  }

  /// Picks photos from the phone, saves each ORIGINAL unchanged in this folder
  /// (name ends with _up.jpg) and, for Flat, also <name>_up_flat.jpg made by the same filter as the camera.
  /// Use it to run a photo that was taken somewhere else through the app's filter.
  Future<void> _uploadPhotos() async {
    final filter = await _askFilter();
    if (filter == null) return;
    final picked = await ImagePicker().pickMultiImage(); // no size or quality given = original file
    if (picked.isEmpty) return;

    var done = 0;
    var failed = 0;
    final base = DateTime.now().millisecondsSinceEpoch;
    for (var i = 0; i < picked.length; i++) {
      if (!mounted) return;
      setState(() => _busyText = 'Saving ${i + 1} of ${picked.length}...');
      try {
        var bytes = await picked[i].readAsBytes();
        final lower = picked[i].path.toLowerCase();
        if (!(lower.endsWith('.jpg') || lower.endsWith('.jpeg'))) {
          // png and others: turn into a jpg at best quality (the folder only shows jpg)
          final decoded = img.decodeImage(bytes);
          if (decoded == null) throw 'not a picture';
          bytes = Uint8List.fromList(img.encodeJpg(decoded, quality: 100));
        }
        final stamp = DateTime.fromMillisecondsSinceEpoch(base + i).toIso8601String().replaceAll(RegExp(r'[^0-9]'), '');
        final target = File('${widget.folderPath}/${widget.folderName}_${stamp}_up.jpg');
        await target.writeAsBytes(bytes);
        if (filter != 'normal') {
          final names = filter == 'all'
              ? allLightFilters
              : filter == 'all_colour'
                  ? lightFilters
                  : filter == 'all_new'
                      ? newFilters
                      : filter == 'all_bw'
                      ? blackWhiteFilters
                      : [filter];
          for (final name in names) {
            if (mounted) setState(() => _busyText = '$name filter ${i + 1} of ${picked.length}...');
            final fixed = await makeFilteredJpg(bytes, name);
            await File(target.path.replaceAll(RegExp(r'\.jpg$'), '_$name.jpg')).writeAsBytes(fixed);
          }
        }
        done++;
      } catch (_) {
        failed++;
      }
    }
    if (!mounted) return;
    setState(() => _busyText = '');
    _load();
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(content: Text('Uploaded $done photo(s)${failed > 0 ? ', $failed failed' : ''}')),
    );
  }

  Future<void> _open(int index) async {
    await Navigator.push(
      context,
      MaterialPageRoute(builder: (_) => _ViewerScreen(files: List.of(_files), start: index, confirm: _confirm)),
    );
    _load(); // some pictures may have been deleted
  }

  @override
  Widget build(BuildContext context) {
    const red = Color(maiRedValue);
    final selecting = _selected.isNotEmpty;
    return Scaffold(
      appBar: AppBar(
        title: Text(selecting ? '${_selected.length} selected' : '${widget.folderName}  (${_files.length})'),
        actions: [
          // small BETA button: new / test options live here
          if (!selecting)
            PopupMenuButton<String>(
              tooltip: 'Beta options',
              enabled: _busyText.isEmpty,
              onSelected: (value) {
                if (value == 'upload') _uploadPhotos();
              },
              itemBuilder: (context) => const [
                PopupMenuItem(
                  value: 'upload',
                  child: ListTile(
                    leading: Icon(Icons.add_photo_alternate),
                    title: Text('Upload photo'),
                    subtitle: Text('Run a photo through the filter'),
                  ),
                ),
              ],
              child: Container(
                margin: const EdgeInsets.symmetric(horizontal: 8),
                padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                decoration: BoxDecoration(
                  border: Border.all(color: Colors.yellowAccent),
                  borderRadius: BorderRadius.circular(10),
                ),
                child: const Text('BETA',
                    style: TextStyle(color: Colors.yellowAccent, fontSize: 12, fontWeight: FontWeight.bold)),
              ),
            ),
          if (selecting)
            IconButton(icon: const Icon(Icons.delete), tooltip: 'Delete selected', onPressed: _deleteSelected),
          if (selecting)
            IconButton(icon: const Icon(Icons.close), onPressed: () => setState(_selected.clear)),
        ],
      ),
      body: Column(children: [
        if (_busyText.isNotEmpty) ...[
          const LinearProgressIndicator(),
          Padding(padding: const EdgeInsets.all(6), child: Text(_busyText)),
        ],
        Expanded(child: _files.isEmpty
          ? const Center(child: Text('No pictures in this folder.'))
          : GridView.builder(
              padding: const EdgeInsets.all(4),
              gridDelegate: const SliverGridDelegateWithFixedCrossAxisCount(
                  crossAxisCount: 3, crossAxisSpacing: 4, mainAxisSpacing: 4),
              itemCount: _files.length,
              itemBuilder: (context, i) {
                final file = _files[i];
                final picked = _selected.contains(file.path);
                return GestureDetector(
                  onTap: () {
                    if (selecting) {
                      setState(() => picked ? _selected.remove(file.path) : _selected.add(file.path));
                    } else {
                      _open(i);
                    }
                  },
                  onLongPress: () => setState(() => _selected.add(file.path)),
                  child: Stack(fit: StackFit.expand, children: [
                    Image.file(file, fit: BoxFit.cover, cacheWidth: 300),
                    if (isFilterCopy(file.path))
                      Positioned(
                        left: 0,
                        right: 0,
                        bottom: 0,
                        child: Container(
                          color: Colors.black87,
                          padding: const EdgeInsets.symmetric(horizontal: 4, vertical: 3),
                          // FittedBox shrinks a long name (GRAY FLAT CLAHE) to fit instead of cutting it
                          child: FittedBox(
                            fit: BoxFit.scaleDown,
                            alignment: Alignment.centerLeft,
                            child: Text(filterLabel(file.path),
                                style: const TextStyle(color: Colors.yellowAccent, fontSize: 12, fontWeight: FontWeight.bold)),
                          ),
                        ),
                      ),
                    if (picked)
                      Container(
                        color: red.withOpacity(0.45),
                        child: const Icon(Icons.check_circle, color: Colors.white, size: 36),
                      ),
                  ]),
                );
              },
            )),
      ]),
    );
  }
}

/// Big view of one picture. Swipe for the next one, bin deletes it for good.
class _ViewerScreen extends StatefulWidget {
  final List<File> files;
  final int start;
  final Future<bool> Function(String) confirm;

  const _ViewerScreen({required this.files, required this.start, required this.confirm});

  @override
  State<_ViewerScreen> createState() => _ViewerScreenState();
}

class _ViewerScreenState extends State<_ViewerScreen> {
  late final PageController _pages = PageController(initialPage: widget.start);
  late final List<File> _files = widget.files;
  late int _index = widget.start;

  Future<void> _delete() async {
    final ok = await widget.confirm('Delete this picture for good? This cannot be undone.');
    if (!ok) return;
    try {
      await _files[_index].delete();
    } catch (_) {}
    _files.removeAt(_index);
    if (_files.isEmpty) {
      if (mounted) Navigator.pop(context);
      return;
    }
    if (_index >= _files.length) _index = _files.length - 1;
    setState(() {});
  }

  @override
  void dispose() {
    _pages.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final name = _files[_index].path.split('/').last;
    return Scaffold(
      backgroundColor: Colors.black,
      appBar: AppBar(
        backgroundColor: Colors.black,
        title: Text(name, style: const TextStyle(fontSize: 13)),
        actions: [IconButton(icon: const Icon(Icons.delete), tooltip: 'Delete', onPressed: _delete)],
      ),
      body: PageView.builder(
        key: ValueKey(_files.length),
        controller: PageController(initialPage: _index),
        itemCount: _files.length,
        onPageChanged: (i) => setState(() => _index = i),
        itemBuilder: (context, i) => InteractiveViewer(child: Image.file(_files[i], fit: BoxFit.contain)),
      ),
    );
  }
}
