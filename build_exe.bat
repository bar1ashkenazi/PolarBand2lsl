@echo off
REM Builds dist\PolarGUI.exe and dist\Polar2LSL.exe (run on Windows).
REM The .exe files include Python, all libraries and Zadig (for the one-time dongle setup),
REM so the computers that run them need nothing installed.
cd /d "%~dp0"
python -m pip install -r requirements.txt pyinstaller || exit /b 1

REM Zadig 2.9 (GPL-3.0, Akeo Consulting), checked against its known SHA-256.
set ZADIG_URL=https://github.com/pbatard/libwdi/releases/download/v1.5.1/zadig-2.9.exe
set ZADIG_SHA=4ECAA95DF3DA3621486A043AEF8B3050B8BAFE7C901402871E816229EF82039B
if not exist vendor mkdir vendor
if not exist vendor\zadig.exe powershell -NoProfile -Command "Invoke-WebRequest '%ZADIG_URL%' -OutFile vendor\zadig.exe" || exit /b 1
powershell -NoProfile -Command "if ((Get-FileHash vendor\zadig.exe).Hash -ne '%ZADIG_SHA%') { Write-Error 'zadig.exe checksum mismatch'; exit 1 }" || exit /b 1

python -m PyInstaller --noconfirm PolarGUI.spec || exit /b 1
echo.
echo Done: dist\PolarGUI.exe and dist\Polar2LSL.exe
