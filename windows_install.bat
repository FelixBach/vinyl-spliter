@echo off
setlocal
pushd "%~dp0"

py -3.12 --version >nul 2>nul
if errorlevel 1 (
    echo Python 3.12 was not found. Install Python 3.12 from python.org.
    pause
    popd
    exit /b 1
)

where ffmpeg >nul 2>nul
if errorlevel 1 (
    echo Note: ffmpeg is missing. Install ffmpeg and add it to PATH.
)

py -3.12 -m pip install ".[gui]"
set "INSTALL_RESULT=%ERRORLEVEL%"
popd

if not "%INSTALL_RESULT%"=="0" (
    echo Installation failed.
    pause
    exit /b %INSTALL_RESULT%
)

echo Installation complete.
echo Start the application with windows_start.bat.
pause
