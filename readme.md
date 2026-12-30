# Vinyl Spliter

Vinyl Spliter splits digitized vinyl sides into individual tracks. It combines
silence detection with target lengths from a CSV track list. In addition to the
CLI, it includes a desktop application with an interactive waveform, player,
editing tools, and project files.

Only **Linux and Windows** are supported.

## About

Vinyl Spliter is a command-line and desktop tool for splitting digitized vinyl
sides into individual tracks. It combines silence detection with editable CSV
track lists and provides noise reduction, declicking, MP3/FLAC/WAV export, and
`.vsplit.json` project files.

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
    [--format mp3|flac|wav] [--bitrate 320k] [--naming title|number_title]
    [--output-dir DIRECTORY] [--export-csv FILE] [--save-project FILE]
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

Export options and metadata overrides:

```bash
python -m vinyl_spliter side_a.wav tracks.csv --side A --format flac \
    --output-dir exported --naming number_title --bitrate 320k \
    --artist "Artist" --album "Album" --year 1977
```

`--format` accepts `mp3`, `flac`, or `wav`; `--bitrate` applies to MP3 exports.
`--naming title` uses track titles, while `--naming number_title` prefixes the
track number. `--output-dir` overrides the default `..._tracks` directory.

Enable restoration and adjust its thresholds from the command line:

```bash
python -m vinyl_spliter side_a.wav tracks.csv --side A \
    --restore-noise --restore-declick --noise-reduction 12 --noise-floor -50 \
    --declick-threshold 2 --declick-window 55 --declick-overlap 75
```

Use `--no-restore` to disable restoration inherited from a project. The CLI
uses the same ffmpeg filters and conservative defaults as the desktop app.

Write the final track list and save or reload a project:

```bash
python -m vinyl_spliter --all tracks.csv --export-csv final.csv \
    --save-project album.vsplit.json
python -m vinyl_spliter --project album.vsplit.json --all --format wav
```

With `--all`, `--export-csv` writes one file per side with `_A`, `_B`, and so on
appended to the requested filename. Project files preserve multiple sides,
independent track intervals, silence settings, and restoration settings. The
interactive GUI waveform and player are desktop features; the CLI provides
interactive cut review when `--no-review` is not used.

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
encodes MP3 at 320 kbit/s by default. MP3, FLAC, and WAV are available through
`--format`. Filenames use the track title by default; collisions are resolved
with `(2)`, `(3)`, and so on. The optional plot is named `side.plot.png`.

The GUI also provides an export preview before writing. Both interfaces write
ID3 tags or Vorbis comments where the selected format supports them.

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
