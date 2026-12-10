@echo off
REM Builds dist\PolarGUI.exe and dist\Polar2LSL.exe (run on Windows).
python -m pip install -r requirements.txt pyinstaller || exit /b 1
python -m PyInstaller --noconfirm PolarGUI.spec || exit /b 1
echo.
echo Done: dist\PolarGUI.exe and dist\Polar2LSL.exe
