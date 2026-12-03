@echo off
REM ===========================================================================
REM Build Switch2ProBridge.exe -- the control panel as a single, no-Python
REM executable. The exe relaunches itself (--run-bridge) to run the USB/Bluetooth
REM bridge. Output: dist\Switch2ProBridge.exe
REM Requires Python 3 + this repo. Installs the build tooling if missing.
REM
REM To make the installer afterwards (needs Inno Setup 6):
REM   iscc installer\Switch2ProBridge.iss
REM which writes dist\Switch2ProBridge-Setup-x.y.z.exe
REM ===========================================================================
cd /d "%~dp0"
echo Installing build tooling (pyinstaller, bleak)...
python -m pip install --quiet --upgrade pyinstaller bleak
if errorlevel 1 exit /b 1
python tools\make_version_info.py version_info.txt
if errorlevel 1 exit /b 1
echo.
echo Building Switch2ProBridge.exe ...
python -m PyInstaller --onefile --windowed --noconfirm --clean ^
  --name Switch2ProBridge ^
  --icon Switch2ProController.ico ^
  --version-file version_info.txt ^
  --paths procon2 ^
  --add-data "procon2/vendor/ViGEmClient.dll;vendor" ^
  --add-data "Switch2ProController.ico;." ^
  --add-data "procon2/assets;assets" ^
  --add-data "THIRD_PARTY_NOTICES.md;." ^
  --collect-all bleak ^
  --collect-all winrt ^
  --hidden-import launch --hidden-import bridge --hidden-import ble_bridge ^
  --hidden-import ble_connect --hidden-import mapping --hidden-import mapping_data ^
  --hidden-import hid --hidden-import winusb --hidden-import haptics ^
  --hidden-import vigem --hidden-import xinput --hidden-import autostart ^
  --hidden-import tray --hidden-import theme --hidden-import widgets ^
  --hidden-import settings --hidden-import remap --hidden-import status ^
  --hidden-import updates --hidden-import version --hidden-import tester ^
  --hidden-import livestate --hidden-import usbip --hidden-import ns2pro ^
  --hidden-import native ^
  procon2\gui.py
if errorlevel 1 exit /b 1
echo.
REM Keep greater-than signs out of echo lines: cmd redirects the text INTO that file.
echo Done. The exe is at dist\Switch2ProBridge.exe
echo Ship it with the "drivers" folder next to it so the app can offer the
echo ViGEmBus install, or build the installer (see the top of this file).
if /i not "%CI%"=="true" pause
