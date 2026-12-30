param(
    [string]$Version = "0.4.0"
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$VenV = Join-Path $Root ".build-venv"
$Python = Join-Path $VenV "Scripts\python.exe"
$PyInstaller = Join-Path $VenV "Scripts\pyinstaller.exe"

if (-not (Test-Path $Python)) {
    & python -m venv $VenV
    if ($LASTEXITCODE -ne 0) { throw "Could not create the Python virtual environment." }
}
& $Python -m pip install --upgrade pip
& $Python -m pip install -e "${Root}[gui,dev]"
if ($LASTEXITCODE -ne 0) { throw "Could not install dependencies." }

New-Item -ItemType Directory -Force -Path (Join-Path $Root "dist") | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $Root "build") | Out-Null
$ffmpeg = Get-Command ffmpeg -ErrorAction SilentlyContinue
if (-not $ffmpeg) {
    $chocoFfmpeg = "C:\tools\ffmpeg\bin\ffmpeg.exe"
    if (Test-Path $chocoFfmpeg) {
        $ffmpeg = Get-Command $chocoFfmpeg
    }
}
$arguments = @(
    "--noconfirm", "--clean", "--onefile", "--windowed",
    "--name", "VinylSpliter.exe",
    "--distpath", (Join-Path $Root "dist"),
    "--workpath", (Join-Path $Root "build\pyinstaller"),
    "--specpath", (Join-Path $Root "build"),
    (Join-Path $Root "vinyl_spliter_app.py")
)
if (-not $ffmpeg) {
    throw "ffmpeg.exe was not found. Install ffmpeg and restart the build."
}
# ffmpeg-shared needs its DLLs next to ffmpeg.exe in the bundle.
$ffmpegDirectory = Split-Path -Parent $ffmpeg.Source
$ffmpegFiles = @($ffmpeg.Source) + @(
    Get-ChildItem -Path $ffmpegDirectory -Filter "*.dll" -File |
        ForEach-Object { $_.FullName }
)
foreach ($ffmpegFile in $ffmpegFiles) {
    $arguments += "--add-binary"
    $arguments += "$ffmpegFile;."
}

& $PyInstaller @arguments
if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed." }

$zipPath = Join-Path $Root "dist\VinylSpliter Windows.zip"
Compress-Archive -Path (Join-Path $Root "dist\VinylSpliter.exe") `
    -DestinationPath $zipPath -Force
Write-Output "Done: $zipPath"
