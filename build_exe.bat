@echo off
REM Builds dist\PolarLive-(version).exe and dist\Polar2LSL.exe (run on Windows).
REM The .exe files include Python, all libraries, the dongle setup tool and dongle firmware,
REM so the computers that run them need nothing installed.
cd /d "%~dp0"
if not exist vendor\wdi-simple.exe (
  echo vendor\wdi-simple.exe is missing. It is compiled from libwdi by the GitHub build:
  echo see .github\workflows\build.yml. Download it from that build, or take the finished .exe.
  exit /b 1
)
python -m pip install -r requirements.txt pyinstaller || exit /b 1
python tools\fetch_firmware.py || exit /b 1
python -m PyInstaller --noconfirm PolarGUI.spec || exit /b 1
echo.
echo Done: dist\PolarLive-(version).exe and dist\Polar2LSL.exe
