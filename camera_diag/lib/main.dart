import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

// Camera diagnostic: lists every camera / sensor the phone shows to an app and lets you take a
// test photo from each one. Send the copied report back so we know if a black-and-white sensor can be used.

void main() => runApp(const DiagApp());

class DiagApp extends StatelessWidget {
  const DiagApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'Camera Diag',
      theme: ThemeData(colorSchemeSeed: Colors.red, useMaterial3: true),
      home: const DiagPage(),
    );
  }
}

class DiagPage extends StatefulWidget {
  const DiagPage({super.key});

  @override
  State<DiagPage> createState() => _DiagPageState();
}

class _DiagPageState extends State<DiagPage> {
  static const _channel = MethodChannel('camera_diag');

  List<Map<String, dynamic>> _cameras = [];
  final Map<String, String> _photos = {};      // button key -> photo path
  final Map<String, String> _errors = {};      // button key -> error text
  final Set<String> _busy = {};
  String _status = 'Press "Scan cameras".';

  Future<void> _scan() async {
    setState(() => _status = 'Asking for camera permission ...');
    final ok = await _channel.invokeMethod<bool>('requestPermission') ?? false;
    if (!ok) {
      setState(() => _status = 'Camera permission was not given. Allow it and press Scan again.');
      return;
    }
    try {
      final raw = await _channel.invokeMethod<List<dynamic>>('listCameras') ?? [];
      setState(() {
        _cameras = raw.map((e) => Map<String, dynamic>.from(e as Map)).toList();
        _status = 'Found ${_cameras.length} camera id(s).';
      });
    } catch (e) {
      setState(() => _status = 'Scan failed: $e');
    }
  }

  Future<void> _capture(String id, String? physicalId) async {
    final key = '$id/${physicalId ?? "main"}';
    setState(() {
      _busy.add(key);
      _errors.remove(key);
    });
    try {
      final path = await _channel.invokeMethod<String>('capture', {'id': id, 'physicalId': physicalId});
      if (path != null) {
        await FileImage(File(path)).evict();
        setState(() => _photos[key] = path);
      }
    } on PlatformException catch (e) {
      setState(() => _errors[key] = e.message ?? e.code);
    } catch (e) {
      setState(() => _errors[key] = '$e');
    } finally {
      setState(() => _busy.remove(key));
    }
  }

  String _report() {
    final b = StringBuffer();
    for (final c in _cameras) {
      b.writeln(c['text']);
    }
    for (final k in _errors.keys) {
      b.writeln('Test photo $k FAILED: ${_errors[k]}');
    }
    for (final k in _photos.keys) {
      b.writeln('Test photo $k OK');
    }
    return b.toString();
  }

  Widget _photoButton(String label, String id, String? physicalId) {
    final key = '$id/${physicalId ?? "main"}';
    return Padding(
      padding: const EdgeInsets.only(right: 8, top: 4),
      child: FilledButton.tonal(
        onPressed: _busy.contains(key) ? null : () => _capture(id, physicalId),
        child: Text(_busy.contains(key) ? 'Working ...' : label),
      ),
    );
  }

  Widget _cameraCard(Map<String, dynamic> c) {
    final id = c['id'] as String;
    final physical = (c['physical'] as List<dynamic>? ?? []).map((e) => '$e').toList();
    final mono = c['mono'] == true;
    final keys = ['$id/main', ...physical.map((p) => '$id/$p')];
    return Card(
      color: mono ? Colors.green.shade100 : null,
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(c['text'] as String, style: const TextStyle(fontFamily: 'monospace', fontSize: 12)),
            if (c['physicalOnly'] == true)
              const Padding(
                padding: EdgeInsets.only(top: 4),
                child: Text('To test this sensor use its "Test photo (sensor ...)" button on the camera that contains it.',
                    style: TextStyle(fontSize: 12, fontStyle: FontStyle.italic)),
              )
            else if (c['available'] == true)
              Wrap(
                children: [
                  _photoButton('Test photo (camera $id)', id, null),
                  for (final p in physical) _photoButton('Test photo (sensor $p)', id, p),
                ],
              ),
            for (final k in keys) ...[
              if (_errors.containsKey(k))
                Padding(
                  padding: const EdgeInsets.only(top: 6),
                  child: Text('$k failed: ${_errors[k]}', style: const TextStyle(color: Colors.red, fontSize: 12)),
                ),
              if (_photos.containsKey(k))
                Padding(
                  padding: const EdgeInsets.only(top: 6),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text('Photo from $k', style: const TextStyle(fontWeight: FontWeight.bold)),
                      Image.file(File(_photos[k]!), height: 220, fit: BoxFit.contain),
                    ],
                  ),
                ),
            ],
          ],
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Camera Diag')),
      body: ListView(
        padding: const EdgeInsets.all(12),
        children: [
          Row(
            children: [
              FilledButton(onPressed: _scan, child: const Text('Scan cameras')),
              const SizedBox(width: 8),
              OutlinedButton(
                onPressed: _cameras.isEmpty
                    ? null
                    : () async {
                        await Clipboard.setData(ClipboardData(text: _report()));
                        if (!mounted) return;
                        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Report copied. Paste it in a message.')));
                      },
                child: const Text('Copy report'),
              ),
            ],
          ),
          Padding(padding: const EdgeInsets.symmetric(vertical: 8), child: Text(_status)),
          for (final c in _cameras) _cameraCard(c),
        ],
      ),
    );
  }
}
