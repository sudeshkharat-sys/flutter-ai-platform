import 'dart:io';

import 'package:permission_handler/permission_handler.dart';
import 'light_filters.dart';

// The red used in the other MAI apps.
const int maiRedValue = 0xFFDC143C;

// All dataset folders live inside this one folder (easy to find with a file manager or a USB cable).
const String rootPath = '/storage/emulated/0/MAI_POC_Camera';

const String lastFolderKey = 'last_folder';
const String hiddenFoldersKey = 'hidden_folders'; // folders removed from the list only (their pictures stay on the phone)
const String shownFiltersKey = 'shown_filters'; // filters shown on the camera screen
const String maxFiltersKey = 'max_filters';     // how many filters the camera screen may show

/// Asks for permission to write in the shared storage.
/// Android 11 and newer: "All files access" (opens a settings page, switch it on and come back).
/// Older Android: the normal storage permission.
Future<bool> askStoragePermission() async {
  if (!Platform.isAndroid) return true;
  var all = await Permission.manageExternalStorage.status;
  if (all.isGranted) return true;
  all = await Permission.manageExternalStorage.request();
  if (all.isGranted) return true;
  final storage = await Permission.storage.request();
  return storage.isGranted;
}

/// Keeps only letters, numbers, - and _ so the name is safe as a folder name.
String cleanName(String text) {
  final trimmed = text.trim().replaceAll(' ', '_');
  return trimmed.replaceAll(RegExp(r'[^A-Za-z0-9_\-]'), '');
}

class FolderInfo {
  final String name;
  final String path;
  final int photos;
  FolderInfo(this.name, this.path, this.photos);
}

/// Originals are saved in <folder>/original/, each filter copy in <folder>/<filter>/.
/// Older pictures sit straight in <folder>/, so those are still counted and shown.
String originalDirPath(String folderPath) => '$folderPath/original';

/// Where the copy of [original] made with [filter] is saved: <folder>/<filter>/<name>_<filter>.jpg
String filterCopyPath(String folderPath, String originalPath, String filter) {
  final name = originalPath.split('/').last.replaceAll(RegExp(r'\.jpg$'), '');
  return '$folderPath/$filter/${name}_$filter.jpg';
}

/// All pictures of a folder: the old ones in the folder itself plus the ones in its sub-folders.
List<File> listPictures(String folderPath) {
  final dir = Directory(folderPath);
  final list = <File>[];
  if (!dir.existsSync()) return list;
  for (final item in dir.listSync(recursive: true)) {
    if (item is File && item.path.toLowerCase().endsWith('.jpg')) list.add(item);
  }
  return list;
}

/// Number of ORIGINAL pictures (filter copies are not counted).
int countPhotos(String folderPath) {
  var count = 0;
  for (final file in listPictures(folderPath)) {
    if (!isFilterCopy(file.path)) count++;
  }
  return count;
}

Future<List<FolderInfo>> listFolders() async {
  final root = Directory(rootPath);
  if (!await root.exists()) {
    await root.create(recursive: true);
  }
  final folders = <FolderInfo>[];
  await for (final item in root.list()) {
    if (item is Directory) {
      final name = item.path.split('/').last;
      folders.add(FolderInfo(name, item.path, countPhotos(item.path)));
    }
  }
  folders.sort((a, b) => a.name.toLowerCase().compareTo(b.name.toLowerCase()));
  return folders;
}

/// Makes the folder (if it is not there yet) and returns its path. Returns null for an empty name.
Future<String?> createFolder(String rawName) async {
  final name = cleanName(rawName);
  if (name.isEmpty) return null;
  final dir = Directory('$rootPath/$name');
  if (!await dir.exists()) {
    await dir.create(recursive: true);
  }
  return dir.path;
}
