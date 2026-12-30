from __future__ import annotations

import itertools
import math
import os
import re
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence

import numpy as np
from pydub import AudioSegment, silence
from pydub.utils import db_to_float


SILENCE_THRESHOLD_DB = -40.0
MIN_SILENCE_LEN_MS = 400
SEEK_STEP_MS = 10
AUDIO_EXTENSIONS = {".mp3", ".wav", ".flac", ".m4a", ".ogg", ".aiff", ".aif"}
WINDOWS_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


@dataclass
class AlbumMeta:
    artist: str | None = None
    album_artist: str | None = None
    album: str | None = None
    year: str | None = None


@dataclass
class Track:
    title: str
    duration_ms: int | None = None
    number: int = 0
    seite: str | None = None
    start_ms: int | None = None
    end_ms: int | None = None

    @property
    def actual_duration_ms(self) -> int | None:
        if self.start_ms is not None and self.end_ms is not None:
            return max(0, self.end_ms - self.start_ms)
        return self.duration_ms


@dataclass
class CutDeviation:
    cut_ms: int
    target_ms: int

    @property
    def difference_ms(self) -> int:
        return self.cut_ms - self.target_ms


def fmt_ms(ms: int | float | None) -> str:
    if ms is None:
        return "--:--"
    value = max(0, int(round(ms)))
    seconds, millis = divmod(value, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{seconds:02d}.{millis:03d}"
    return f"{minutes}:{seconds:02d}.{millis:03d}"


def _duration_parts(value: str, allow_milliseconds: bool = False) -> int | None:
    value = value.strip()
    if not value:
        return None
    if ":" not in value:
        if allow_milliseconds and re.fullmatch(r"\d+", value):
            return int(value)
        return None
    parts = value.split(":")
    if len(parts) not in (2, 3):
        return None
    if len(parts) == 2:
        if not re.fullmatch(r"\d+", parts[0]):
            return None
        hours = 0
        minutes = int(parts[0])
    else:
        if not all(re.fullmatch(r"\d+", part) for part in parts[:2]):
            return None
        hours = int(parts[0])
        minutes = int(parts[1])
    if not re.fullmatch(r"\d+(?:\.\d+)?", parts[-1]):
        return None
    seconds = float(parts[-1])
    if minutes >= 60 or seconds >= 60:
        return None
    return int(round((hours * 3600 + minutes * 60 + seconds) * 1000))


def parse_duration_input(value: str) -> int:
    parsed = _duration_parts(value, allow_milliseconds=True)
    if parsed is None:
        raise ValueError(f"Invalid duration: {value!r}")
    return parsed


def sanitize(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name)
    cleaned = cleaned.strip().rstrip(". ")
    if not cleaned:
        cleaned = "Track"
    if cleaned.split(".", 1)[0].upper() in WINDOWS_RESERVED_NAMES:
        cleaned = "_" + cleaned
    if len(cleaned) > 180:
        cleaned = cleaned[:180].rstrip(". ")
    return cleaned or "Track"


def unique_path(folder: Path, base: str, ext: str = ".mp3") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    existing = {path.name.casefold() for path in folder.iterdir() if path.is_file()}
    candidate = folder / f"{base}{ext}"
    index = 2
    while candidate.name.casefold() in existing:
        candidate = folder / f"{base} ({index}){ext}"
        index += 1
    return candidate


def _csv_row(parts: list[str]) -> Track | None:
    raw_parts = parts
    parts = [part.strip() for part in parts]
    possibilities: list[tuple[int, Track]] = []
    for side_count in (1, 0):
        core_count = len(parts) - side_count
        if core_count < 2:
            continue
        core = parts[:core_count]
        side = parts[-1].strip() if side_count else None
        if side_count and not side:
            continue

        if len(core) >= 3 and core[-1].isdigit():
            duration = _duration_parts(core[-2])
            title = ",".join(raw_parts[:len(core) - 2]).strip()
            if duration is not None and title:
                priority = 0 if side_count else 1
                possibilities.append((priority, Track(
                    title=title,
                    duration_ms=duration,
                    number=int(core[-1]),
                    seite=side,
                )))

        if core[-1].isdigit():
            title = ",".join(raw_parts[:len(core) - 1]).strip()
            if title:
                priority = 2 if side_count else 3
                possibilities.append((priority, Track(
                    title=title,
                    duration_ms=None,
                    number=int(core[-1]),
                    seite=side,
                )))

    if not possibilities:
        return None
    possibilities.sort(key=lambda item: item[0])
    return possibilities[0][1]


def parse_csv(path: Path) -> tuple[AlbumMeta, list[Track]]:
    path = Path(path)
    meta = AlbumMeta()
    tracks: list[Track] = []
    in_header = True

    for line_number, line in enumerate(
        path.read_text(encoding="utf-8-sig").splitlines(), start=1
    ):
        stripped = line.strip()
        if in_header:
            if stripped == "#":
                in_header = False
                continue
            if stripped.startswith("#"):
                body = stripped[1:].strip()
                if ":" in body:
                    key, value = body.split(":", 1)
                    key = key.strip().lower()
                    value = value.strip()
                    if key == "artist":
                        meta.artist = value
                    elif key == "album artist":
                        meta.album_artist = value
                    elif key == "album":
                        meta.album = value
                    elif key == "year":
                        meta.year = value
                continue
            in_header = False

        if not stripped or stripped.startswith("#"):
            continue
        parts = stripped.split(",")
        normalized = [part.strip().lower() for part in parts]
        if (
            len(normalized) >= 3
            and normalized[0] in {"titel", "title"}
            and normalized[1] in {"länge", "length", "dauer"}
        ):
            continue
        track = _csv_row(parts)
        if track is None:
            print(f"WARNING: Skipped line {line_number} (format): {stripped}")
            continue
        tracks.append(track)

    tracks.sort(key=lambda track: (track.seite or "", track.number))
    return meta, tracks


def group_by_seite(tracks: Sequence[Track]) -> dict[str, list[Track]]:
    if all(track.seite is None for track in tracks):
        return {"": list(tracks)}
    groups: dict[str, list[Track]] = {}
    for track in tracks:
        groups.setdefault(track.seite or "", []).append(track)
    for group in groups.values():
        group.sort(key=lambda track: track.number)
    return groups


def _detect_silence_with_progress(
    audio: AudioSegment,
    min_silence_len: int,
    silence_thresh: float,
    seek_step: int,
    progress_callback: Callable[[int], None],
) -> list[list[int]]:
    seg_len = len(audio)
    if seg_len < min_silence_len:
        progress_callback(100)
        return []
    if seek_step <= 0:
        raise ValueError("seek_step must be greater than zero.")
    threshold = db_to_float(silence_thresh) * audio.max_possible_amplitude
    silence_starts: list[int] = []
    last_slice_start = seg_len - min_silence_len
    regular_starts = range(0, last_slice_start + 1, seek_step)
    slice_starts = regular_starts
    extra_slice = bool(last_slice_start % seek_step)
    if extra_slice:
        slice_starts = itertools.chain(regular_starts, [last_slice_start])
    slice_count = len(regular_starts) + int(extra_slice)
    last_progress = -1

    for index, start in enumerate(slice_starts, start=1):
        audio_slice = audio[start:start + min_silence_len]
        if audio_slice.rms <= threshold:
            silence_starts.append(start)
        progress = min(99, round(index * 100 / slice_count))
        if progress != last_progress:
            last_progress = progress
            progress_callback(progress)

    if not silence_starts:
        progress_callback(100)
        return []

    silent_ranges: list[list[int]] = []
    previous = silence_starts.pop(0)
    current_range_start = previous
    for silence_start in silence_starts:
        continuous = silence_start == previous + seek_step
        silence_has_gap = silence_start > previous + min_silence_len
        if not continuous and silence_has_gap:
            silent_ranges.append([current_range_start, previous + min_silence_len])
            current_range_start = silence_start
        previous = silence_start
    silent_ranges.append([current_range_start, previous + min_silence_len])
    progress_callback(100)
    return silent_ranges


def find_silence_ranges(
    audio: AudioSegment,
    threshold_db: float = SILENCE_THRESHOLD_DB,
    min_silence_len_ms: int = MIN_SILENCE_LEN_MS,
    seek_step_ms: int = SEEK_STEP_MS,
    *,
    progress_callback: Callable[[int], None] | None = None,
) -> list[tuple[int, int]]:
    if progress_callback is None:
        return silence.detect_silence(
            audio,
            min_silence_len=min_silence_len_ms,
            silence_thresh=threshold_db,
            seek_step=seek_step_ms,
        )
    return _detect_silence_with_progress(
        audio,
        min_silence_len_ms,
        threshold_db,
        seek_step_ms,
        progress_callback,
    )


def find_silence_centers(
    audio: AudioSegment,
    threshold_db: float = SILENCE_THRESHOLD_DB,
    min_silence_len_ms: int = MIN_SILENCE_LEN_MS,
    seek_step_ms: int = SEEK_STEP_MS,
    *,
    progress_callback: Callable[[int], None] | None = None,
) -> list[int]:
    return [
        (start + end) // 2
        for start, end in find_silence_ranges(
            audio,
            threshold_db,
            min_silence_len_ms,
            seek_step_ms,
            progress_callback=progress_callback,
        )
    ]


def _pick_evenly(candidates: Sequence[int], count: int) -> list[int]:
    if count <= 0:
        return []
    ordered = sorted(candidates)
    if len(ordered) < count:
        raise RuntimeError(
            f"Not enough silence candidates ({len(ordered)}) for {count} cuts."
        )
    if len(ordered) == count:
        return ordered
    indices = np.linspace(0, len(ordered) - 1, count).round().astype(int)
    picked = sorted({ordered[index] for index in indices})
    if len(picked) < count:
        for candidate in ordered:
            if candidate not in picked:
                picked.append(candidate)
                if len(picked) == count:
                    break
        picked.sort()
    return picked


def build_tracks_from_silence(
    tracks: list[Track], candidates: Sequence[int], total_ms: int
) -> list[Track]:
    if not tracks:
        return tracks
    count = len(tracks)
    if all(track.duration_ms is not None for track in tracks):
        return tracks

    if all(track.duration_ms is None for track in tracks):
        boundary_count = count - 1
        if boundary_count and len(candidates) < boundary_count:
            raise RuntimeError(
                f"Not enough silence candidates ({len(candidates)}) for "
                f"{count} tracks ({boundary_count} boundaries needed)."
            )
        cuts = _pick_evenly(candidates, boundary_count)
        bounds = [0, *cuts, total_ms]
        for index, track in enumerate(tracks):
            track.duration_ms = max(0, bounds[index + 1] - bounds[index])
        return tracks

    cumulative: list[int | None] = [0] + [None] * count
    for index, track in enumerate(tracks):
        if track.duration_ms is not None and cumulative[index] is not None:
            cumulative[index + 1] = cumulative[index] + track.duration_ms
    cumulative[-1] = total_ms
    for index in range(count - 1, -1, -1):
        track = tracks[index]
        if track.duration_ms is not None and cumulative[index + 1] is not None:
            value = cumulative[index + 1] - track.duration_ms
            if value >= 0:
                cumulative[index] = value

    changed = True
    while changed:
        changed = False
        index = 0
        while index < count:
            if tracks[index].duration_ms is not None:
                index += 1
                continue
            run_start = index
            while index < count and tracks[index].duration_ms is None:
                index += 1
            run_end = index
            start = cumulative[run_start]
            end = cumulative[run_end]
            if start is None or end is None:
                continue
            run_length = run_end - run_start
            if run_length <= 0 or end < start:
                raise RuntimeError("Invalid time range for unknown track lengths.")
            average, remainder = divmod(end - start, run_length)
            for offset in range(run_length):
                tracks[run_start + offset].duration_ms = average + (
                    1 if offset >= run_length - remainder else 0
                )
            position = start
            for offset in range(run_length):
                position += tracks[run_start + offset].duration_ms or 0
                cumulative[run_start + offset + 1] = position
            changed = True

    unknown = [track for track in tracks if track.duration_ms is None]
    if unknown:
        known_sum = sum(
            track.duration_ms or 0 for track in tracks if track.duration_ms is not None
        )
        remaining = total_ms - known_sum
        if remaining < len(unknown):
            raise RuntimeError(
                "Known track lengths exceed the audio length or leave "
                "no positive remaining length for unknown tracks."
            )
        average, remainder = divmod(remaining, len(unknown))
        for index, track in enumerate(unknown):
            track.duration_ms = average + (1 if index < remainder else 0)

    return tracks


def cumulative_targets(tracks: Sequence[Track]) -> list[int]:
    targets: list[int] = []
    total = 0
    for track in tracks[:-1]:
        if track.duration_ms is None:
            raise RuntimeError("Not all track lengths are known.")
        total += track.duration_ms
        targets.append(total)
    return targets


def choose_cuts(
    candidates: Sequence[int],
    tracks: Sequence[Track],
    total_ms: int,
    verbose: bool = False,
) -> list[int]:
    cut_count = len(tracks) - 1
    if cut_count <= 0:
        return []
    if any(track.duration_ms is None for track in tracks):
        raise RuntimeError("Not all track lengths are known.")
    targets = cumulative_targets(tracks)
    ordered = sorted({
        int(candidate) for candidate in candidates if 0 < int(candidate) < total_ms
    })
    if len(ordered) < cut_count:
        raise RuntimeError(
            f"Only {len(ordered)} silence candidates for {cut_count} cuts. "
            "Please adjust the threshold or minimum silence length."
        )

    candidate_count = len(ordered)
    infinity = float("inf")
    costs = [[infinity] * candidate_count for _ in range(cut_count)]
    previous = [[-1] * candidate_count for _ in range(cut_count)]
    for candidate_index, candidate in enumerate(ordered):
        costs[0][candidate_index] = abs(candidate - targets[0])

    for cut_index in range(1, cut_count):
        for candidate_index in range(cut_index, candidate_count):
            best_cost = infinity
            best_previous = -1
            for previous_index in range(cut_index - 1, candidate_index):
                previous_cost = costs[cut_index - 1][previous_index]
                if not math.isfinite(previous_cost):
                    continue
                cost = previous_cost + abs(ordered[candidate_index] - targets[cut_index])
                if cost < best_cost:
                    best_cost = cost
                    best_previous = previous_index
            costs[cut_index][candidate_index] = best_cost
            previous[cut_index][candidate_index] = best_previous

    final_costs = costs[-1]
    if not any(math.isfinite(cost) for cost in final_costs):
        raise RuntimeError("The silence candidates do not allow a valid cut sequence.")
    candidate_index = min(
        (index for index, cost in enumerate(final_costs) if math.isfinite(cost)),
        key=lambda index: final_costs[index],
    )
    cuts = [0] * cut_count
    for cut_index in range(cut_count - 1, -1, -1):
        cuts[cut_index] = ordered[candidate_index]
        candidate_index = previous[cut_index][candidate_index]
        if candidate_index < 0 and cut_index:
            raise RuntimeError("Invalid cut sequence during optimization.")

    if verbose:
        for index, (cut, target) in enumerate(zip(cuts, targets), start=1):
            difference = cut - target
            flag = "OK" if abs(difference) <= 1500 else "WARNING"
            print(
                f"  Cut {index}: {fmt_ms(cut)}  "
                f"(target {fmt_ms(target)}, delta {difference:+d} ms) {flag}"
            )
    return cuts


def cut_deviations(cuts: Sequence[int], tracks: Sequence[Track]) -> list[CutDeviation]:
    try:
        targets = cumulative_targets(tracks)
    except RuntimeError:
        return []
    return [CutDeviation(cut, target) for cut, target in zip(cuts, targets)]


def ensure_monotonic(cuts: Sequence[int], total_ms: int) -> list[int]:
    if not cuts:
        return []
    result: list[int] = []
    lower = 1
    for index, cut in enumerate(cuts):
        upper = total_ms - (len(cuts) - index)
        if upper < lower:
            raise RuntimeError("Too many cuts for the audio length.")
        value = max(lower, min(int(cut), upper))
        result.append(value)
        lower = value + 1
    return result


def apply_cuts(tracks: list[Track], cuts: Sequence[int], total_ms: int) -> list[int]:
    valid_cuts = ensure_monotonic(cuts, total_ms)
    bounds = [0, *valid_cuts, total_ms]
    for index, track in enumerate(tracks):
        track.start_ms = bounds[index]
        track.end_ms = bounds[index + 1]
    return valid_cuts


def track_bounds(
    tracks: Sequence[Track], cuts: Sequence[int], total_ms: int
) -> list[tuple[int, int]]:
    legacy_bounds = [0, *cuts, total_ms]
    bounds: list[tuple[int, int]] = []
    for index, track in enumerate(tracks):
        default_start = legacy_bounds[index] if index < len(legacy_bounds) else 0
        default_end = (
            legacy_bounds[index + 1]
            if index + 1 < len(legacy_bounds)
            else total_ms
        )
        start = track.start_ms if track.start_ms is not None else default_start
        end = track.end_ms if track.end_ms is not None else default_end
        bounds.append((start, end))
    return bounds


def validate_track_bounds(
    tracks: Sequence[Track], bounds: Sequence[tuple[int, int]], total_ms: int
) -> None:
    if len(tracks) != len(bounds):
        raise ValueError("The number of track boundaries does not match the track list.")
    previous_end = 0
    for index, (start, end) in enumerate(bounds):
        if start < 0 or end > total_ms or end <= start:
            raise ValueError(f"Invalid time range for track {index + 1}.")
        if index and start < previous_end:
            raise ValueError(
                f"Track {index + 1} starts before track {index} ends."
            )
        previous_end = end


def cuts_from_tracks(tracks: Sequence[Track]) -> list[int]:
    cuts: list[int] = []
    for track in tracks[:-1]:
        if track.end_ms is None:
            raise RuntimeError("Not all track end positions are known.")
        cuts.append(track.end_ms)
    return cuts


def peak_envelope(
    audio: AudioSegment, buckets: int = 4000, *, normalize: bool = True
) -> np.ndarray:
    samples = np.asarray(audio.get_array_of_samples(), dtype=np.float32)
    if samples.size == 0:
        return np.zeros(1, dtype=np.float32)
    channels = max(1, audio.channels)
    if channels > 1:
        usable = samples.size - samples.size % channels
        samples = samples[:usable].reshape(-1, channels).mean(axis=1)
    samples = np.abs(samples)
    bucket_size = max(1, len(samples) // max(1, buckets))
    trimmed = samples[: len(samples) - len(samples) % bucket_size]
    if trimmed.size == 0:
        trimmed = samples
        bucket_size = 1
    envelope = trimmed.reshape(-1, bucket_size).max(axis=1)
    maximum = float(envelope.max()) if envelope.size else 0.0
    if normalize and maximum > 0:
        envelope = envelope / maximum
    return envelope.astype(np.float32)


def plot_overview(
    audio: AudioSegment,
    candidates: Sequence[int],
    cuts: Sequence[int],
    tracks: Sequence[Track],
    targets: Sequence[int],
    outfile: Path,
    seite_label: str = "",
) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    envelope = peak_envelope(audio)
    total_ms = max(1, len(audio))
    times = np.linspace(0, total_ms / 1000, len(envelope))
    figure, axis = plt.subplots(figsize=(16, 4.5))
    axis.plot(times, envelope, color="#444444", linewidth=0.6)
    axis.fill_between(times, -envelope, envelope, color="#888888", alpha=0.4)
    for index, target in enumerate(targets):
        axis.axvline(
            target / 1000,
            color="#1f77b4",
            linestyle="--",
            alpha=0.55,
            linewidth=0.8,
            label="Target" if index == 0 else None,
        )
    if candidates:
        axis.scatter(
            [candidate / 1000 for candidate in candidates],
            [-1.05] * len(candidates),
            marker="|",
            color="#2ca02c",
            s=80,
            label=f"Silence ({len(candidates)})",
        )
    for index, cut in enumerate(cuts):
        axis.axvline(
            cut / 1000,
            color="red",
            linewidth=1.2,
            label="Cut" if index == 0 else None,
        )
    bounds = track_bounds(tracks, cuts, total_ms)
    for index, track in enumerate(tracks):
        start, end = bounds[index]
        midpoint = (start + end) / 2000
        axis.text(
            midpoint,
            1.12,
            f"{track.number}. {track.title}",
            ha="center",
            va="bottom",
            fontsize=8,
        )
    axis.set_xlabel("Time (s)")
    axis.set_ylabel("Amplitude (normalized)")
    axis.set_title(f"Vinyl Spliter – side {seite_label}" if seite_label else "Vinyl Spliter")
    axis.set_ylim(-1.2, 1.4)
    axis.set_xlim(0, total_ms / 1000)
    axis.legend(loc="upper right", fontsize=8)
    axis.grid(alpha=0.2)
    figure.tight_layout()
    figure.savefig(outfile, dpi=130)
    plt.close(figure)
    print(f"Plot saved: {outfile}")


def configure_ffmpeg() -> str | None:
    directories: list[Path] = []
    if getattr(sys, "frozen", False):
        directories.append(Path(sys.executable).parent)
        bundle_directory = getattr(sys, "_MEIPASS", None)
        if bundle_directory:
            directories.append(Path(bundle_directory))
    for directory in directories:
        for executable in ("ffmpeg.exe", "ffmpeg"):
            candidate = directory / executable
            if candidate.is_file():
                os.environ["PATH"] = str(directory) + os.pathsep + os.environ.get("PATH", "")
                AudioSegment.converter = str(candidate)
                return str(candidate)
    executable = shutil.which("ffmpeg")
    if executable:
        AudioSegment.converter = executable
    return executable


def require_ffmpeg() -> str:
    executable = configure_ffmpeg()
    if not executable:
        raise RuntimeError(
            "ffmpeg was not found. Install ffmpeg and add it to PATH."
        )
    return executable


def _set_id3_frames(tags, track: Track, meta: AlbumMeta) -> None:
    from mutagen.id3 import TALB, TDRC, TIT2, TPE1, TPE2, TRCK

    tags.delall("TIT2")
    tags.delall("TRCK")
    tags.add(TIT2(encoding=3, text=track.title))
    tags.add(TRCK(encoding=3, text=str(track.number)))
    for frame, value in (
        (TALB, meta.album),
        (TPE1, meta.artist),
        (TPE2, meta.album_artist),
        (TDRC, meta.year),
    ):
        tags.delall(frame.__name__)
        if value:
            tags.add(frame(encoding=3, text=value))


def tag_exported_file(path: Path, track: Track, meta: AlbumMeta, format_name: str) -> None:
    format_name = format_name.lower()
    if format_name == "mp3":
        from mutagen.id3 import ID3, ID3NoHeaderError

        try:
            tags = ID3(path)
        except ID3NoHeaderError:
            tags = ID3()
        _set_id3_frames(tags, track, meta)
        tags.save(path)
        return
    if format_name == "flac":
        from mutagen.flac import FLAC

        audio = FLAC(path)
        values = {
            "title": track.title,
            "tracknumber": str(track.number),
            "album": meta.album,
            "artist": meta.artist,
            "albumartist": meta.album_artist,
            "date": meta.year,
        }
        for key, value in values.items():
            if value:
                audio[key] = str(value)
        audio.save()
        return
    if format_name == "wav":
        from mutagen.wave import WAVE

        audio = WAVE(path)
        if audio.tags is None:
            audio.add_tags()
        _set_id3_frames(audio.tags, track, meta)
        audio.save()
        return
    raise ValueError(f"Unsupported export format: {format_name}")


def export_tracks(
    audio: AudioSegment,
    tracks: Sequence[Track],
    cuts: Sequence[int],
    meta: AlbumMeta,
    output_dir: Path,
    *,
    output_format: str = "mp3",
    bitrate: str = "320k",
    naming: str = "title",
    progress_callback: Callable[[int, int, Path], None] | None = None,
) -> list[Path]:
    output_format = output_format.lower().lstrip(".")
    if output_format not in {"mp3", "flac", "wav"}:
        raise ValueError("Export format must be mp3, flac, or wav.")
    if len(tracks) != len(cuts) + 1:
        raise ValueError("The number of tracks and cuts does not match.")
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    bounds = track_bounds(tracks, cuts, len(audio))
    validate_track_bounds(tracks, bounds, len(audio))
    written: list[Path] = []
    for index, track in enumerate(tracks):
        if naming == "number_title":
            base = sanitize(f"{track.number:02d} - {track.title}")
        elif naming == "title":
            base = sanitize(track.title)
        else:
            raise ValueError(f"Unknown naming scheme: {naming}")
        outfile = unique_path(output_dir, base, f".{output_format}")
        start, end = bounds[index]
        chunk = audio[start:end]
        export_options = {"format": output_format}
        if output_format == "mp3":
            export_options["bitrate"] = bitrate
        chunk.export(outfile, **export_options)
        tag_exported_file(outfile, track, meta, output_format)
        written.append(outfile)
        if progress_callback:
            progress_callback(index + 1, len(tracks), outfile)
    return written


def split_and_tag(
    input_path: Path,
    tracks: list[Track],
    cuts: list[int],
    meta: AlbumMeta,
) -> list[Path]:
    require_ffmpeg()
    audio = AudioSegment.from_file(input_path)
    output_dir = input_path.parent / f"{input_path.stem}_tracks"
    paths = export_tracks(audio, tracks, cuts, meta, output_dir)
    for path in paths:
        print(f"Written: {path.name}")
    return paths


def find_audio_for_seite(folder: Path, seite: str) -> Path | None:
    folder = Path(folder)
    side = seite.strip().lower()
    if not side:
        return None
    candidates = sorted(
        (
            path for path in folder.iterdir()
            if path.is_file() and path.suffix.lower() in AUDIO_EXTENSIONS
        ),
        key=lambda path: path.name.casefold(),
    )
    escaped = re.escape(side)
    patterns = [
        re.compile(rf"(?:^|[\s_-])seite[\s_-]{escaped}(?:$|[\s_-])", re.IGNORECASE),
        re.compile(rf"(?:^|[\s_-]){escaped}(?:$|[\s_-])", re.IGNORECASE),
    ]
    for pattern in patterns:
        for path in candidates:
            if pattern.search(path.stem):
                return path
    return None
