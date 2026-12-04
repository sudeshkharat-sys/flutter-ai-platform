import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'common.dart';
import 'folder_screen.dart';

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  SystemChrome.setPreferredOrientations([DeviceOrientation.portraitUp]);
  runApp(const MaiPocCameraApp());
}

class MaiPocCameraApp extends StatelessWidget {
  const MaiPocCameraApp({super.key});

  @override
  Widget build(BuildContext context) {
    const red = Color(maiRedValue);
    return MaterialApp(
      title: 'MAI POC Camera',
      debugShowCheckedModeBanner: false,
      theme: ThemeData(
        useMaterial3: true,
        colorScheme: ColorScheme.fromSeed(seedColor: red, primary: red),
        appBarTheme: const AppBarTheme(backgroundColor: red, foregroundColor: Colors.white),
      ),
      home: const FolderScreen(),
    );
  }
}
