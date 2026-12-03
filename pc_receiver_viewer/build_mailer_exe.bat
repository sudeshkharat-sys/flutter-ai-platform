@echo off
rem Builds fetch_and_mail.exe: the small program that mails the daily report.
rem Run it once on a Windows PC that has Python (use your flutter-ai environment):
rem     build_mailer_exe.bat
rem The result is  dist\mailer\fetch_and_mail.exe  (Python and pywin32 are inside it).
rem The viewer address, passwords and recipients are NOT inside: they are saved next to
rem the exe in mail_settings.json when you run  fetch_and_mail.exe --setup-viewer  and
rem fetch_and_mail.exe --setup-outlook

cd /d "%~dp0"

python -m pip install pyinstaller pywin32
if errorlevel 1 goto failed

python -m PyInstaller --onefile --distpath dist\mailer --name fetch_and_mail --icon icon.ico --hidden-import win32com.client --hidden-import pythoncom --hidden-import pywintypes fetch_and_mail.py
if errorlevel 1 goto failed

echo.
echo Done:  %~dp0dist\mailer\fetch_and_mail.exe
echo Copy that exe to the PC that will send the mail, then on that PC run:
echo     fetch_and_mail.exe --setup-viewer
echo     fetch_and_mail.exe --setup-outlook
echo     fetch_and_mail.exe 2026-12-01 --outlook-show
goto end

:failed
echo.
echo BUILD FAILED - send the messages above.

:end
pause
