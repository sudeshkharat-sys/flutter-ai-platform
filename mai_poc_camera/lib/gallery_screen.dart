import 'dart:io';

import 'package:flutter/material.dart';

import 'common.dart';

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
          if (selecting)
            IconButton(icon: const Icon(Icons.delete), tooltip: 'Delete selected', onPressed: _deleteSelected),
          if (selecting)
            IconButton(icon: const Icon(Icons.close), onPressed: () => setState(_selected.clear)),
        ],
      ),
      body: _files.isEmpty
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
                    if (file.path.endsWith('_flat.jpg'))
                      const Positioned(
                        left: 4,
                        bottom: 4,
                        child: Text('FLAT', style: TextStyle(color: Colors.yellowAccent, fontSize: 11, fontWeight: FontWeight.bold)),
                      ),
                    if (picked)
                      Container(
                        color: red.withOpacity(0.45),
                        child: const Icon(Icons.check_circle, color: Colors.white, size: 36),
                      ),
                  ]),
                );
              },
            ),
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
