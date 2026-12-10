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

REM Realtek RTL8761B firmware (redistributable, from the Linux firmware collection),
REM needed by many USB dongles (e.g. Mercusys, TP-Link) that use Realtek chips.
set FW=https://gitlab.com/kernel-firmware/linux-firmware/-/raw/main
if not exist vendor\rtk_firmware mkdir vendor\rtk_firmware
powershell -NoProfile -Command "$ErrorActionPreference='Stop'; $d='vendor\rtk_firmware'; $f=@{'rtl8761bu_fw.bin'='rtl_bt/rtl8761bu_fw.bin'; 'rtl8761bu_config.bin'='rtl_bt/rtl8761bu_config.bin'; 'LICENCE.rtlwifi_firmware.txt'='LICENSES/LICENCE.rtlwifi_firmware.txt'}; foreach ($k in $f.Keys) { if (-not (Test-Path \"$d\$k\")) { Invoke-WebRequest \"%FW%/$($f[$k])\" -OutFile \"$d\$k\" } }; $want=@{'rtl8761bu_fw.bin'='1D7A9597349AD89344FA16C1913D3E39E9A12E966E417CA16871BC79BBE59EDB'; 'rtl8761bu_config.bin'='6C28A3F07C6A30ED208C4B64862A23F02B7D93543EA980EDD24DF16BAB45095F'}; foreach ($k in $want.Keys) { if ((Get-FileHash \"$d\$k\").Hash -ne $want[$k]) { throw \"$k checksum mismatch\" } }" || exit /b 1

python -m PyInstaller --noconfirm PolarGUI.spec || exit /b 1
echo.
echo Done: dist\PolarGUI.exe and dist\Polar2LSL.exe
