@echo off
setlocal

py -3.12 --version >nul 2>nul
if errorlevel 1 (
    echo Python 3.12 was not found. Install Python 3.12 from python.org.
    pause
    exit /b 1
)

py -3.12 -c "import vinyl_spliter" >nul 2>nul
if errorlevel 1 (
    echo Vinyl Spliter is not installed. Run windows_install.bat first.
    pause
    exit /b 1
)

start "" py -3.12 -m vinyl_spliter --gui
