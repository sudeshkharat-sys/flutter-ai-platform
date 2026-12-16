import 'dart:io';

import 'package:flutter/material.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'camera_screen.dart';
import 'common.dart';
import 'gallery_screen.dart';

/// First screen: pick a folder or create a new one.
class FolderScreen extends StatefulWidget {
  const FolderScreen({super.key});

  @override
  State<FolderScreen> createState() => _FolderScreenState();
}

class _FolderScreenState extends State<FolderScreen> {
  bool _loading = true;
  bool _allowed = false;
  String _error = '';
  String _lastFolder = '';
  List<FolderInfo> _folders = [];
  List<String> _hidden = [];   // folders removed from this list only (pictures are still on the phone)

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = '';
    });
    try {
      final allowed = await askStoragePermission();
      final prefs = await SharedPreferences.getInstance();
      final last = prefs.getString(lastFolderKey) ?? '';
      final hidden = prefs.getStringList(hiddenFoldersKey) ?? [];
      var folders = <FolderInfo>[];
      if (allowed) {
        folders = (await listFolders()).where((f) => !hidden.contains(f.name)).toList();
      }
      if (!mounted) return;
      setState(() {
        _allowed = allowed;
        _lastFolder = last;
        _folders = folders;
        _hidden = hidden;
        _loading = false;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _error = '$e';
        _loading = false;
      });
    }
  }

  Future<void> _openCamera(String name, String path) async {
    final prefs = await SharedPreferences.getInstance();
    if (_hidden.contains(name)) {
      await prefs.setStringList(hiddenFoldersKey, _hidden.where((h) => h != name).toList()); // same name again: show it
    }
    await prefs.setString(lastFolderKey, name);
    if (!mounted) return;
    await Navigator.push(
      context,
      MaterialPageRoute(builder: (_) => CameraScreen(folderName: name, folderPath: path)),
    );
    _load(); // photo counts may have changed
  }

  Future<void> _openGallery(String name, String path) async {
    await Navigator.push(
      context,
      MaterialPageRoute(builder: (_) => GalleryScreen(folderName: name, folderPath: path)),
    );
    _load(); // pictures may have been deleted
  }

  /// Delete button of a folder: two choices.
  /// 1) remove it from this list only (the pictures stay on the phone), 2) delete the folder and all pictures for good.
  Future<void> _deleteFolder(FolderInfo folder) async {
    final choice = await showDialog<String>(
      context: context,
      builder: (context) => SimpleDialog(
        title: Text('Delete "${folder.name}"?'),
        children: [
          SimpleDialogOption(
            onPressed: () => Navigator.pop(context, 'hide'),
            child: const Text('Remove from this list only\n(pictures stay on the phone)'),
          ),
          SimpleDialogOption(
            onPressed: () => Navigator.pop(context, 'delete'),
            child: Text('Delete folder AND all ${folder.photos} pictures\n(cannot be undone)',
                style: const TextStyle(color: Colors.red, fontWeight: FontWeight.bold)),
          ),
          SimpleDialogOption(
            onPressed: () => Navigator.pop(context),
            child: const Text('Cancel'),
          ),
        ],
      ),
    );
    if (choice == null || !mounted) return;
    if (choice == 'delete') {
      final sure = await showDialog<bool>(
        context: context,
        builder: (context) => AlertDialog(
          title: const Text('Delete for good?'),
          content: Text('The folder "${folder.name}" and every picture in it (originals and filter copies) will be deleted from the phone.'),
          actions: [
            TextButton(onPressed: () => Navigator.pop(context, false), child: const Text('Cancel')),
            TextButton(onPressed: () => Navigator.pop(context, true), child: const Text('Delete')),
          ],
        ),
      );
      if (sure != true) return;
      try {
        await Directory(folder.path).delete(recursive: true);
      } catch (e) {
        if (!mounted) return;
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('Could not delete: $e')));
        return;
      }
    } else {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setStringList(hiddenFoldersKey, [..._hidden, folder.name]);
    }
    _load();
  }

  Future<void> _newFolder() async {
    final controller = TextEditingController();
    final name = await showDialog<String>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('New folder'),
        content: TextField(
          controller: controller,
          autofocus: true,
          decoration: const InputDecoration(
            labelText: 'Folder name',
            helperText: 'Letters, numbers, - and _ only. Example: black_part',
          ),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context), child: const Text('Cancel')),
          TextButton(onPressed: () => Navigator.pop(context, controller.text), child: const Text('Create')),
        ],
      ),
    );
    if (name == null) return;
    final path = await createFolder(name);
    if (path == null) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Please type a folder name')));
      return;
    }
    await _openCamera(cleanName(name), path);
  }

  @override
  Widget build(BuildContext context) {
    const red = Color(maiRedValue);
    return Scaffold(
      appBar: AppBar(
        title: const Row(children: [
          Icon(Icons.photo_camera, color: Colors.white),
          SizedBox(width: 10),
          Text('MAI POC Camera'),
        ]),
      ),
      floatingActionButton: _allowed
          ? FloatingActionButton.extended(
              backgroundColor: red,
              foregroundColor: Colors.white,
              onPressed: _newFolder,
              icon: const Icon(Icons.create_new_folder),
              label: const Text('New folder'),
            )
          : null,
      body: _body(red),
    );
  }

  Widget _body(Color red) {
    if (_loading) {
      return const Center(child: CircularProgressIndicator());
    }
    if (_error.isNotEmpty) {
      return Center(child: Padding(padding: const EdgeInsets.all(24), child: Text('Error: $_error')));
    }
    if (!_allowed) {
      return Center(
        child: Padding(
          padding: const EdgeInsets.all(24),
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            const Text(
              'The app needs permission to save pictures in a folder you can open later.\n\n'
              'On the next screen switch "Allow access to manage all files" ON, then come back.',
              textAlign: TextAlign.center,
            ),
            const SizedBox(height: 16),
            ElevatedButton(onPressed: _load, child: const Text('Allow storage')),
          ]),
        ),
      );
    }
    return Column(children: [
      Container(
        width: double.infinity,
        color: const Color(0xFFFFF0F0),
        padding: const EdgeInsets.all(12),
        child: const Text(
          'Pick a folder, or make a new one. Every picture is saved in the folder you pick.\n'
          'Pictures are in: $rootPath',
          style: TextStyle(fontSize: 12),
        ),
      ),
      Expanded(
        child: _folders.isEmpty
            ? const Center(child: Text('No folders yet.\nTap "New folder" to start.', textAlign: TextAlign.center))
            : ListView(
                children: [
                  for (final folder in _folders)
                    ListTile(
                      leading: Icon(Icons.folder, color: red, size: 36),
                      title: Text(folder.name, style: const TextStyle(fontWeight: FontWeight.bold)),
                      subtitle: Text(
                        '${folder.photos} pictures${folder.name == _lastFolder ? '   (last used)' : ''}',
                      ),
                      trailing: Row(mainAxisSize: MainAxisSize.min, children: [
                        IconButton(
                          tooltip: 'See pictures',
                          icon: Icon(Icons.visibility, color: red, size: 28),
                          onPressed: () => _openGallery(folder.name, folder.path),
                        ),
                        IconButton(
                          tooltip: 'Delete folder',
                          icon: const Icon(Icons.delete_outline, color: Colors.grey, size: 28),
                          onPressed: () => _deleteFolder(folder),
                        ),
                        const SizedBox(width: 12), // gap so the delete and camera icons are not touched by mistake
                        Icon(Icons.photo_camera, color: red),
                      ]),
                      onTap: () => _openCamera(folder.name, folder.path),
                    ),
                  const SizedBox(height: 80),
                ],
              ),
      ),
    ]);
  }
}
