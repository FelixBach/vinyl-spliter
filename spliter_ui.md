# Vinyl Spliter GUI

A desktop application for comfortably splitting digitized vinyl sides into
individual tracks. Compared with the CLI script, the GUI provides:

- An **editable track table** (title, length, side — directly in the app)
- An **interactive waveform** with **draggable cut markers**
- **Snap to silence** so markers automatically land in quiet passages
- A **built-in player** for checking transitions
- **CSV and project-file import/export**
- **Split and tagging** like the CLI, with preview and progress

Status: **Implemented** — the CLI and desktop application are included.

## 1. Goals

| Goal | Description |
|---|---|
| **Start without a CSV** | Tracks can be created directly in the GUI |
| **Full control** | Every cut marker can be moved with the mouse |
| **Fast results** | Automatic detection provides a good initial suggestion |
| **Transparent** | Warnings highlight deviations; plots are available in the app |
| **Resumable** | Project files save the working state |
| **Cross-platform** | Linux and Windows |

## 2. Technology stack

| Component | Choice | Reason |
|---|---|---|
| Language | **Python 3.10+** | Existing splitting logic remains reusable |
| GUI framework | **PySide6** (Qt, LGPL) | Mature, cross-platform widgets |
| Waveform rendering | Custom Qt widget | Zooming, scrolling, draggable markers, suitable for large arrays |
| Audio decoding | `pydub` (ffmpeg) or `soundfile` | Same as the CLI script |
| Audio playback | `QtMultimedia` (included in PySide6) | No additional package required |
| Peak calculation | `numpy` | Same as the CLI script |
| ID3 tagging | `mutagen` | Same as the CLI script |
| Project file | JSON | Simple, readable, versionable |
| Distribution | `PyInstaller` | Linux binaries; Windows installation from source is described in the README |

**Why not web/Electron?** Dragging markers in a real waveform is possible in a
browser, but audio decoding and performance are simpler in Python. The app stays
offline and local.

## 3. Architecture

```text
GUI (PySide6)
├── Audio file + CSV loading
├── Editable track table
├── Waveform view with draggable cut markers and labels
└── Player (play/pause, position, loop)
                       │ signals / slots
Controller / model
├── Album and tracks (data model with undo)
├── Silence detection (from the CLI script)
├── Dynamic-programming optimization (from the CLI script)
├── CSV import/export
└── Split and tagging (from the CLI script)
                       │
Audio engine
├── Decoding (ffmpeg/pydub/soundfile)
├── Playback (QtMultimedia)
└── Peak envelope for the waveform
```

**Separation:** model (data), view (GUI), and controller (logic). Existing
Python logic from the CLI script becomes a **service** that does not know about
the GUI.

## 4. Feature scope

### 4.1 File import

- **Choose audio** (file dialog): mp3, wav, flac, m4a, ogg, aiff
- **Import CSV** (optional): format like the CLI (`#` header, then rows)
- **Start without CSV**: empty table and **Detect silence / create tracks** button
- **Multiple sides**: tabs per audio file or per side
- **Open project file** (see 4.8)

### 4.2 Editable track table

Columns: `#`, title, start, end, length, side, actions.

- **Double-click** title/length for inline editing
- **Insert/remove/move rows** with buttons and the context menu
- **Split a track** at the cursor position
- **Merge two tracks**
- **Detect lengths from silence** to fill the table
- **Recalculate automatic split** using dynamic programming with current lengths
  and silence information
- **Bidirectional synchronization**: table changes move waveform markers;
  dragging a marker updates the table

### 4.3 Waveform view

Core interaction:

- **Peak envelope** of the whole side as background (zoom and horizontal scroll)
- **Cut markers** as vertical lines, **draggable with the mouse**
- **Track labels** above regions (titles), selectable by click
- **Silence candidates** as green markers at the bottom
- **Snap to silence**: while dragging, a marker locks into the next detected
  silence (tolerance about ±300 ms, can be disabled)
- **Zoom**: mouse wheel/keyboard; horizontal and vertical
- **Cursor**: click sets the playback position; select a range for looping
- **Marker context menu**: cut here, delete, snap to silence

### 4.4 Player

- **Play / pause / stop**, position in ms
- **Loop** for the whole file or selected track
- **Previous/next track** jumps between cut markers
- **A/B loop** for checking a transition
- Waveform cursor follows playback (auto-scroll)

### 4.5 Review / warnings

- **Live display** per track: “Length differs 1.8 s from target”
- **Warning panel** lists all anomalies
- **Double-click a warning** to zoom to that position in the waveform

### 4.6 Export

- **Split and tagging** like the CLI
- **Options**:
  - Format: mp3 / flac / wav
  - Bitrate (for mp3)
  - Output folder
  - Naming scheme: title only (default), title (2) on collision, or optional
    `01 - title`
- **Preview list** of “files to be written” before splitting
- **Progress bar** per track
- **Write CSV back** with final lengths for resumption

### 4.7 Silence detection (parameters)

- **Threshold** (dBFS) and **minimum length** (ms) can be adjusted in the GUI
- **Detect** restarts the analysis
- **Recalculate automatic split** applies dynamic programming with current values
- Results appear immediately in the table and waveform

### 4.8 Persistence

- **Project file** (`.vsplit.json`) stores:
  - Audio path(s)
  - Album metadata (artist, album artist, album, year)
  - Track list with final cut positions and titles
  - Silence parameters
  - Last zoom / last position
- **Auto-save** on changes (optional)
- **Undo / redo** for table and waveform changes
- **CSV export** remains available for CLI compatibility

## 5. UI layout

```text
Menu: File  Edit  View  Extras  Help
Toolbar: [Open] [Load CSV] [Export CSV] [Split]
Album metadata       Track table
Artist:   [       ]  #  Title  Length  Side
Album:    [       ]
Year:     [       ]
Side:     [  A  v  ]
Silence parameters
Threshold: [ -40 ] dB
Min. len:  [ 400 ] ms
[Detect] [Recalculate]

Waveform (zoomable/scrollable, draggable markers)
Player: [Play] [Pause] [Stop]  0:03.412 / 22:14.300  [Loop] [A/B]
Status: 6 tracks | 5 cuts | 1 warning  [Details]
```

An optional **detail panel** next to the table can contain:

- Waveform excerpt around the selected track
- Buttons “Start here”, “End here”, “Snap to silence”

## 6. Libraries in detail

| Purpose | Library |
|---|---|
| GUI | **PySide6** (Qt, LGPL) |
| Waveform | Custom Qt widget with NumPy peaks |
| Audio decoding | `pydub` / `soundfile` + `audioread` |
| Playback | `QtMultimedia` (in PySide6) or `simpleaudio` |
| Peak calculation | `numpy` |
| Tags | `mutagen` |
| Project file | JSON (standard library) |
| Distribution | `PyInstaller` or `briefcase` |

## 7. Implementation roadmap

1. **Skeleton**: GUI window, open file, load audio, display a static peak envelope
2. **Table**: show/edit tracks, CSV import/export
3. **Automatic detection**: add silence candidates and dynamic programming from
   the CLI script, fill the table, draw markers
4. **Interaction**: draggable markers, snap to silence, bidirectional
   table/waveform synchronization
5. **Player**: playback, cursor, previous/next track, A/B loop
6. **Export**: split and tagging, progress display, preview
7. **Persistence**: project file, undo/redo
8. **Polish**: warning panel, zoom presets, keyboard shortcuts, binary distribution

Each step is independently runnable — the app grows incrementally.

## 8. Reuse from the CLI script

Most of the **controller** remains unchanged:

| CLI function | Role in the GUI |
|---|---|
| `parse_csv` | Service, also callable from the table |
| `find_silence_centers` | Unchanged |
| `build_tracks_from_silence` | Unchanged |
| `choose_cuts` | Unchanged |
| `split_and_tag` | Unchanged |
| `plot_overview` | Omitted — replaced by the interactive waveform |

The GUI is a **layer on top**, not a reimplementation of the logic.

## 9. What the CLI script cannot do — and the GUI can

| CLI | GUI |
|---|---|
| CSV must exist beforehand | Create the table directly in the app |
| Cuts only through CSV lengths | Drag markers with the mouse |
| Plot as a static PNG | Live, zoomable/scrollable waveform |
| No player | Integrated playback |
| No undo | Undo/redo |
| No saved state | Project file for resumption |
| No split progress | Progress bar per track |

## 10. Deliberate scope boundaries

- **No vinyl recording** (a different tool does that)
- **No cloud sync**
- **No multi-user functionality**
- **No automatic cover downloading** (optional later)

Noise reduction and declicking are available in the current application through
the restoration dialog; they do not need to be part of the basic splitting
workflow.

## 11. Reference: CLI script

This document describes the GUI variant. The CLI (`vinyl-spliter.py` or
`python -m vinyl_spliter`) remains available for batch processing and
automation and uses the same audio logic.
