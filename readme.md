# Vinyl Spliter

Vinyl Spliter splits digitized vinyl sides into individual tracks. It combines
silence detection with target lengths from a CSV track list. In addition to the
CLI, it includes a desktop application with an interactive waveform, player,
editing tools, and project files.

Only **Linux and Windows** are supported.

## Requirements

- Python 3.10 or newer
- ffmpeg available on `PATH`
- PySide6 for the desktop application (installed by the `gui` extra)

Install ffmpeg on Ubuntu/Debian:

```bash
sudo apt install ffmpeg
```

Install ffmpeg on Windows with Chocolatey:

```powershell
choco install ffmpeg -y
```

Alternatively, install ffmpeg manually and add its `bin` directory to `PATH`.
`pip install ffmpeg` does not install the ffmpeg binary.

## Installation from source

```bash
python -m pip install -e ".[gui]"
python -m vinyl_spliter --gui
```

For development and tests:

```bash
python -m pip install -e ".[gui,dev]"
pytest
```

## Windows installation

Windows users install from the source code; no Windows binary release is
provided.

1. Install Python 3.12 and ffmpeg. On Windows, ffmpeg can be installed with
   Chocolatey:

   ```powershell
   choco install ffmpeg -y
   ```

   Make sure `C:\tools\ffmpeg\bin` is on `PATH`, then open a new Command Prompt.
2. Download and extract the source code, or clone the repository.
3. Open Command Prompt in the project directory and run:

   ```cmd
   py -3.12 -m pip install ".[gui]"
   py -3.12 -m vinyl_spliter --gui
   ```

The GUI starts directly after installation.

## CLI

Split one side with an explicit audio file:

```bash
python -m vinyl_spliter side_a.wav tracks.csv --side A
```

The complete invocation is:

```bash
python -m vinyl_spliter AUDIO TRACKS.csv [--side A] [--no-plot] [--no-review]
```

Process all sides in a CSV automatically:

```bash
python -m vinyl_spliter --all TRACKS.csv [--no-plot] [--no-review]
```

The legacy `vinyl-spliter.py` and `split_vinyl.py` entry points remain available
as wrappers. `--no-review` skips interactive cut confirmation and is useful for
batch processing.

Additional analysis options:

```bash
python -m vinyl_spliter AUDIO TRACKS.csv --threshold -35 --min-silence 600
```

## CSV format

Optional metadata headers use `#` comments:

```text
#Artist: Pink Floyd
#Album: The Wall
#Year: 1979
#
Title,Length,TrackNumber,Side
Another Brick in the Wall Pt. 1,3:42,1,A
Atom Heart Mother, Suite,23:44,2,A
```

Rows are parsed from right to left. Titles may contain commas. Length uses
`mm:ss` or `h:mm:ss`, the track number is an integer, and the side is optional.
Sides may contain letters or numbers. Without a side column, the file is treated
as one side and the audio file must be supplied directly. Legacy German CSV
headers remain accepted for compatibility.

## Desktop application

Start the application with:

```bash
vinyl-spliter-gui
```

or:

```bash
python -m vinyl_spliter --gui
```

The application provides:

- Audio and CSV import, plus CSV export
- An editable track table with add, delete, duplicate, move, split, and merge
  actions
- Independent track start/end times and gaps between tracks
- Track table and waveform directly in the main window
- Audio preservation when importing a CSV; for multiple sides, the side matching
  the audio filename is detected
- Artist, album artist, album, and year fields refreshed immediately after CSV
  import
- Noise and click restoration through **Edit → Restoration...** in a separate,
  non-modal dialog
- Progress display during background processing
- Position slider and clickable comparison waveform for seeking
- Original/restored comparison with a shared amplitude scale
- Interactive waveform with draggable cuts, zoom, scrolling, and snapping
- Timestamp below the main waveform when clicking or playing
- Yellow marker at the first track start in the main waveform
- Scrollable main area; player and status line remain visible at the bottom in
  fullscreen or small windows
- Background silence analysis with progress display and automatic cut
  recalculation
- Player with track loop, Previous/Next, and A/B loop
- Warnings for deviations greater than 1.5 seconds
- Export as MP3, FLAC, or WAV with preview, bitrate, and naming options
- ID3 tags and Vorbis comments
- `.vsplit.json` project files, optional auto-save, and undo/redo

Without a CSV, the application can create a track list from detected silences
using **Detect silence / create tracks**.

## Restoration

Optional restoration uses the ffmpeg filters `afftdn` and `adeclick`. Conservative
default settings are:

- Noise reduction: `nr=12`
- Noise floor: `-50 dB`
- Declick threshold: `2.0`
- Declick window: `55 ms`
- Declick overlap: `75 ms`

Use **Start restoration** to process audio in the background. **Play restored
track** plays an existing restored file that matches the current settings;
restoration does not start automatically during playback. **Play original**
returns to the source audio. The comparison view shows original and restored
audio with a common amplitude scale. Export can optionally include restoration.

## Output

CLI export writes tracks to a `..._tracks` directory next to the audio file and
encodes MP3 at 320 kbit/s by default. Filenames use the track title; collisions
are resolved with `(2)`, `(3)`, and so on. The optional plot is named
`side.plot.png`.

The GUI can also write FLAC and WAV files. An export preview is shown before
writing.

## Builds

Linux builds an executable and a Debian package:

```bash
bash packaging/build_linux.sh
```

The GitHub Actions workflow tests and builds on Ubuntu. Tags matching `v*` also
publish a GitHub release containing only Linux artifacts. Windows installation
is described above; no Windows release artifacts are produced.

Builds require Python 3.10+, PyInstaller, and ffmpeg. Build artifacts are not
committed to the repository.

## Limitations

Reliable automatic cuts require audible pauses between tracks. With crossfades,
live recordings, or very short pauses, markers must be adjusted manually. CSV
lengths are target values and may differ because of playback speed or turntable
variation.
