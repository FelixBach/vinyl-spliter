from __future__ import annotations

import argparse
import copy
import sys
import tempfile
from pathlib import Path
from typing import Sequence

from pydub import AudioSegment

from .restoration import RestorationSettings, restore_audio
from .project import ProjectData, load_project, save_project

from .core import (
    MIN_SILENCE_LEN_MS,
    SEEK_STEP_MS,
    SILENCE_THRESHOLD_DB,
    AlbumMeta,
    Track,
    apply_cuts,
    build_tracks_from_silence,
    choose_cuts,
    cut_deviations,
    cumulative_targets,
    export_tracks,
    find_audio_for_seite,
    find_silence_centers,
    fmt_ms,
    group_by_seite,
    parse_csv,
    parse_duration_input,
    peak_envelope,
    plot_overview,
    require_ffmpeg,
    sanitize,
    track_bounds,
    validate_track_bounds,
)


class RestartRequested(Exception):
    pass


def _argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="vinyl-spliter",
        description="Split digital vinyl sides using silence detection and a CSV track list.",
    )
    parser.add_argument(
        "paths",
        nargs="*",
        metavar="PATH",
        help="AUDIO TRACKS.csv, or TRACKS.csv with --all",
    )
    parser.add_argument("--all", dest="all_sides", action="store_true", help="Process all CSV sides")
    parser.add_argument("--alle", dest="all_sides", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--side", dest="side", help="Use only this side in single-side mode")
    parser.add_argument("--seite", dest="side", help=argparse.SUPPRESS)
    parser.add_argument("--no-plot", action="store_true", help="Do not generate a PNG waveform")
    parser.add_argument(
        "--no-review",
        action="store_true",
        help="Do not show interactive cut confirmation",
    )
    parser.add_argument("--threshold", type=float, default=SILENCE_THRESHOLD_DB)
    parser.add_argument("--min-silence", type=int, default=MIN_SILENCE_LEN_MS)
    parser.add_argument("--seek-step", type=int, default=SEEK_STEP_MS)
    parser.add_argument(
        "--format",
        "--output-format",
        dest="output_format",
        choices=("mp3", "flac", "wav"),
        default="mp3",
        help="Export format (default: mp3)",
    )
    parser.add_argument("--bitrate", default="320k", help="MP3 bitrate (default: 320k)")
    parser.add_argument(
        "--naming",
        choices=("title", "number_title"),
        default="title",
        help="Output filename scheme (default: title)",
    )
    parser.add_argument("--output-dir", type=Path, help="Output directory")
    parser.add_argument("--restore-noise", action="store_true", help="Enable noise reduction")
    parser.add_argument("--restore-declick", action="store_true", help="Enable declicking")
    parser.add_argument("--noise-reduction", type=float, default=12.0, help="Noise reduction strength")
    parser.add_argument("--noise-floor", type=float, default=-50.0, help="Noise floor in dB")
    parser.add_argument("--declick-threshold", type=float, default=2.0, help="Declick threshold")
    parser.add_argument("--declick-window", type=float, default=55.0, help="Declick window in ms")
    parser.add_argument("--declick-overlap", type=float, default=75.0, help="Declick overlap in ms")
    parser.add_argument("--export-csv", type=Path, help="Write the final track list to CSV")
    parser.add_argument("--project", type=Path, help="Load a .vsplit.json project")
    parser.add_argument("--save-project", type=Path, help="Save the final project as .vsplit.json")
    parser.add_argument("--no-restore", action="store_true", help="Disable restoration for this run")
    parser.add_argument("--artist", help="Override the artist")
    parser.add_argument("--album-artist", help="Override the album artist")
    parser.add_argument("--album", help="Override the album title")
    parser.add_argument("--year", help="Override the release year")
    parser.add_argument("--version", action="version", version="%(prog)s 1.0.0")
    return parser


def _review_tracks(
    tracks: list[Track], cuts: list[int], total_ms: int
) -> tuple[list[Track], list[int]] | None:
    while True:
        bounds = [0, *cuts, total_ms]
        print("\n" + "=" * 70)
        print("DETECTED TRACKS")
        print("=" * 70)
        for index, track in enumerate(tracks):
            duration = bounds[index + 1] - bounds[index]
            print(
                f"  [{index + 1:2d}] {track.number:02d}. {track.title:<40s} "
                f"{fmt_ms(duration):>12s}  (start {fmt_ms(bounds[index])})"
            )
        print(f"\nTotal: {fmt_ms(total_ms)} | {len(tracks)} tracks | {len(cuts)} cuts")
        print("\nOptions:")
        print("  [Enter]  accept and split")
        print("  [t]      Rename title")
        print("  [l]      Adjust a track length")
        print("  [n]      Set a cut position manually in ms")
        print("  [r]      Restart with different silence settings")
        print("  [q]      cancel")
        choice = input("\n> ").strip().lower()
        if choice in ("",):
            return tracks, cuts
        if choice == "q":
            print("Cancelled.")
            return None
        if choice == "r":
            raise RestartRequested()
        try:
            if choice == "t":
                index = int(input("Track number (1-based): ")) - 1
                if not 0 <= index < len(tracks):
                    raise ValueError
                title = input(f"New title for '{tracks[index].title}': ").strip()
                if title:
                    tracks[index].title = title
                continue
            if choice in ("l", "n"):
                number = int(input("Track/cut number (1-based): ")) - 1
                if choice == "l":
                    if not 0 <= number < len(tracks):
                        raise ValueError
                    if number == len(tracks) - 1:
                        print("WARNING: The last track length is determined by the end of the file.")
                        continue
                    value = parse_duration_input(input("New length (for example 3:42 or 222000 ms): "))
                    new_position = bounds[number] + value
                    if not bounds[number] < new_position < total_ms:
                        raise ValueError
                    cuts[number] = new_position
                else:
                    if not 0 <= number < len(cuts):
                        raise ValueError
                    new_position = int(input("New position in ms: "))
                    if not 0 < new_position < total_ms:
                        raise ValueError
                    cuts[number] = new_position
                cuts = apply_cuts(tracks, cuts, total_ms)
                continue
            print("WARNING: Unknown option.")
        except (ValueError, RuntimeError) as error:
            print(f"WARNING: {error if str(error) else 'Invalid input.'}")


def _prompt_threshold_change(args: argparse.Namespace) -> None:
    try:
        value = input(f"New threshold [{args.threshold}]: ").strip()
        if value:
            args.threshold = float(value)
        value = input(f"New minimum silence length [{args.min_silence}] ms: ").strip()
        if value:
            args.min_silence = int(value)
    except (EOFError, ValueError):
        print("WARNING: Invalid input; keeping the previous values.")


def _restoration_settings(args: argparse.Namespace) -> RestorationSettings:
    return RestorationSettings(
        noise_reduction_enabled=args.restore_noise and not args.no_restore,
        declick_enabled=args.restore_declick and not args.no_restore,
        noise_reduction=args.noise_reduction,
        noise_floor=args.noise_floor,
        declick_threshold=args.declick_threshold,
        declick_window=args.declick_window,
        declick_overlap=args.declick_overlap,
    )


def _load_processing_audio(audio_path: Path, args: argparse.Namespace) -> AudioSegment:
    audio = AudioSegment.from_file(audio_path)
    settings = _restoration_settings(args)
    if not settings.any_enabled():
        return audio

    settings.filter_chain()
    print("Restoring audio track ...")
    with tempfile.TemporaryDirectory(prefix="vinyl-spliter-") as tempdir:
        restored_path = Path(tempdir) / "restored.wav"
        restore_audio(audio_path, restored_path, settings, total_ms=len(audio))
        restored = AudioSegment.from_file(restored_path)

    target_length = len(audio)
    if len(restored) < target_length:
        restored += AudioSegment.silent(
            duration=target_length - len(restored),
            frame_rate=restored.frame_rate,
            channels=restored.channels,
        )
    elif len(restored) > target_length:
        restored = restored[:target_length]
    print("Restoration complete.")
    return restored


def _write_track_csv(
    path: Path,
    meta: AlbumMeta,
    tracks: Sequence[Track],
    cuts: Sequence[int],
    total_ms: int,
    side_label: str,
) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    bounds = track_bounds(tracks, cuts, total_ms)
    with path.open("w", encoding="utf-8", newline="") as handle:
        for key, value in (
            ("Artist", meta.artist),
            ("Album Artist", meta.album_artist),
            ("Album", meta.album),
            ("Year", meta.year),
        ):
            if value:
                handle.write(f"#{key}: {value}\n")
        handle.write("#\n")
        handle.write("Title,Length,TrackNumber,Side\n")
        for track, (start, end) in zip(tracks, bounds):
            fields = [
                track.title,
                fmt_ms(end - start),
                str(track.number),
                side_label or track.seite or "",
            ]
            handle.write(",".join(fields) + "\n")
    return path


def _csv_output_path(args: argparse.Namespace, side_label: str) -> Path | None:
    if args.export_csv is None:
        return None
    if not args.all_sides:
        return args.export_csv
    side = sanitize(side_label or "all")
    return args.export_csv.with_name(
        f"{args.export_csv.stem}_{side}{args.export_csv.suffix}"
    )


def _apply_metadata_args(meta: AlbumMeta, args: argparse.Namespace) -> None:
    for field in ("artist", "album_artist", "album", "year"):
        value = getattr(args, field)
        if value is not None:
            setattr(meta, field, value)


def _process_side(
    audio_path: Path,
    tracks: Sequence[Track],
    meta: AlbumMeta,
    side_label: str,
    args: argparse.Namespace,
    candidates: Sequence[int] | None = None,
    cuts: Sequence[int] | None = None,
) -> dict[str, object] | None:
    require_ffmpeg()
    print(f"\n=== Side {side_label or '(single)'} -> {audio_path.name} ===")
    audio = _load_processing_audio(audio_path, args)
    total_ms = len(audio)
    print(f"Audio length: {fmt_ms(total_ms)}")
    if candidates is None:
        candidates = find_silence_centers(
            audio,
            threshold_db=args.threshold,
            min_silence_len_ms=args.min_silence,
            seek_step_ms=args.seek_step,
        )
        print(
            f"{len(candidates)} silence candidates found "
            f"(threshold {args.threshold} dB, minimum length {args.min_silence} ms)"
        )
    else:
        candidates = [int(value) for value in candidates]
        print(f"Using {len(candidates)} loaded silence candidates")

    local_tracks = copy.deepcopy(list(tracks))
    cuts_were_loaded = cuts is not None
    if cuts is None:
        local_tracks = build_tracks_from_silence(local_tracks, candidates, total_ms)
        cuts = choose_cuts(candidates, local_tracks, total_ms, verbose=True)
    else:
        cuts = [int(value) for value in cuts]
        if len(local_tracks) != len(cuts) + 1:
            raise ValueError("The number of tracks and cuts does not match.")
        bounds = track_bounds(local_tracks, cuts, total_ms)
        validate_track_bounds(local_tracks, bounds, total_ms)
        for track, (start, end) in zip(local_tracks, bounds):
            track.duration_ms = end - start

    if not args.no_review:
        reviewed = _review_tracks(local_tracks, cuts, total_ms)
        if reviewed is None:
            return None
        local_tracks, cuts = reviewed
    if cuts_were_loaded:
        bounds = track_bounds(local_tracks, cuts, total_ms)
        validate_track_bounds(local_tracks, bounds, total_ms)
    else:
        cuts = apply_cuts(local_tracks, cuts, total_ms)
        bounds = track_bounds(local_tracks, cuts, total_ms)
        validate_track_bounds(local_tracks, bounds, total_ms)
    for track, (start, end) in zip(local_tracks, bounds):
        track.duration_ms = end - start

    if not args.no_plot:
        targets = cumulative_targets(local_tracks)
        plot_path = audio_path.with_suffix(".plot.png")
        plot_overview(audio, candidates, cuts, local_tracks, targets, plot_path, side_label)

    for deviation in cut_deviations(cuts, local_tracks):
        if abs(deviation.difference_ms) > 1500:
            print(
                f"WARNING: Cut {fmt_ms(deviation.cut_ms)} differs from target "
                f"{fmt_ms(deviation.target_ms)} by {deviation.difference_ms:+d} ms."
            )

    output_dir = args.output_dir or audio_path.parent / f"{audio_path.stem}_tracks"
    written = export_tracks(
        audio,
        local_tracks,
        cuts,
        meta,
        output_dir,
        output_format=args.output_format,
        bitrate=args.bitrate,
        naming=args.naming,
    )
    for path in written:
        print(f"Written: {path}")

    csv_path = _csv_output_path(args, side_label)
    if csv_path is not None:
        _write_track_csv(csv_path, meta, local_tracks, cuts, total_ms, side_label)
        print(f"CSV written: {csv_path}")
    return {
        "audio_path": audio_path,
        "meta": meta,
        "tracks": local_tracks,
        "cuts": cuts,
        "candidates": list(candidates),
        "side": side_label,
        "total_ms": total_ms,
        "written": written,
        "csv_path": csv_path,
    }


def _run_with_restart(
    audio_path: Path,
    tracks: Sequence[Track],
    meta: AlbumMeta,
    side_label: str,
    args: argparse.Namespace,
    candidates: Sequence[int] | None = None,
    cuts: Sequence[int] | None = None,
) -> dict[str, object] | None:
    while True:
        try:
            return _process_side(
                audio_path, tracks, meta, side_label, args, candidates, cuts
            )
        except RestartRequested:
            _prompt_threshold_change(args)
            candidates = None
            cuts = None


def process_seite(
    audio_path: Path,
    tracks: list[Track],
    meta: AlbumMeta,
    seite_label: str,
    do_plot: bool,
) -> bool:
    args = _argument_parser().parse_args([])
    args.no_plot = not do_plot
    return _run_with_restart(Path(audio_path), tracks, meta, seite_label, args) is not None


def _apply_project_args(
    args: argparse.Namespace, project: ProjectData, raw_args: Sequence[str]
) -> None:
    option_names = {argument.split("=", 1)[0] for argument in raw_args}
    for attribute, option, value in (
        ("threshold", "--threshold", project.threshold_db),
        ("min_silence", "--min-silence", project.min_silence_len_ms),
        ("seek_step", "--seek-step", project.seek_step_ms),
    ):
        if option not in option_names:
            setattr(args, attribute, value)

    restoration_options = {
        "--restore-noise",
        "--restore-declick",
        "--noise-reduction",
        "--noise-floor",
        "--declick-threshold",
        "--declick-window",
        "--declick-overlap",
    }
    if not restoration_options.intersection(option_names):
        settings = project.restoration
        args.restore_noise = settings.noise_reduction_enabled
        args.restore_declick = settings.declick_enabled
        args.noise_reduction = settings.noise_reduction
        args.noise_floor = settings.noise_floor
        args.declick_threshold = settings.declick_threshold
        args.declick_window = settings.declick_window
        args.declick_overlap = settings.declick_overlap
    if "--no-restore" in option_names:
        args.restore_noise = False
        args.restore_declick = False


def _project_jobs(project: ProjectData, args: argparse.Namespace) -> list[tuple]:
    if args.all_sides and args.side:
        raise ValueError("--side cannot be used together with --all.")
    states = dict(project.side_states)
    if project.side not in states:
        states[project.side] = {
            "audio_path": project.audio_path,
            "tracks": project.tracks,
            "cuts": project.cuts,
            "candidates": project.candidates,
        }
    if not states:
        raise ValueError("The project contains no sides.")

    if args.side is not None:
        if args.side not in states:
            raise ValueError(f"Side '{args.side}' was not found in the project.")
        selected = [args.side]
    elif args.all_sides:
        selected = list(states)
    else:
        selected = [project.side] if project.side in states else [next(iter(states))]

    jobs = []
    for side in selected:
        state = states[side]
        audio_path = state.get("audio_path")
        if audio_path is None and side == project.side:
            audio_path = project.audio_path
        if audio_path is None:
            raise ValueError(f"No audio file for side {side or '(single)'}.")
        jobs.append(
            (
                side,
                audio_path,
                list(state.get("tracks", [])),
                list(state.get("cuts", [])),
                list(state.get("candidates", [])),
            )
        )
    return jobs


def _save_project_results(
    path: Path,
    results: Sequence[dict[str, object]],
    args: argparse.Namespace,
    base_project: ProjectData | None = None,
) -> None:
    if not results:
        return
    project = copy.deepcopy(base_project) if base_project is not None else ProjectData()
    project.meta = results[0]["meta"]
    project.threshold_db = args.threshold
    project.min_silence_len_ms = args.min_silence
    project.seek_step_ms = args.seek_step
    project.restoration = _restoration_settings(args)
    processed_sides = set()
    for result in results:
        side = str(result["side"])
        processed_sides.add(side)
        project.side_states[side] = {
            "audio_path": result["audio_path"],
            "tracks": result["tracks"],
            "cuts": result["cuts"],
            "candidates": result["candidates"],
        }

    current = None
    if base_project is None or project.side not in project.side_states:
        current = results[0]
        project.side = str(current["side"])
    elif project.side in processed_sides:
        current = next(
            result for result in results if str(result["side"]) == project.side
        )
    if current is not None:
        project.audio_path = current["audio_path"]
        project.tracks = current["tracks"]
        project.cuts = current["cuts"]
        project.candidates = current["candidates"]
    save_project(path, project)
    print(f"Project saved: {path}")


def _resolve_paths(args: argparse.Namespace) -> tuple[Path | None, Path]:
    if args.all_sides:
        if args.side:
            raise ValueError("--side cannot be used together with --all.")
        if len(args.paths) != 1:
            raise ValueError("--all expects exactly one CSV file.")
        return None, Path(args.paths[0])
    if len(args.paths) != 2:
        raise ValueError("Expected AUDIO TRACKS.csv or --all TRACKS.csv.")
    return Path(args.paths[0]), Path(args.paths[1])


def main(argv: Sequence[str] | None = None) -> int:
    parser = _argument_parser()
    raw_args = list(sys.argv[1:] if argv is None else argv)
    args = parser.parse_args(raw_args)
    try:
        if args.project is not None:
            if args.paths:
                raise ValueError("--project does not accept AUDIO or CSV paths")
            base_project = load_project(args.project)
            meta = base_project.meta
            _apply_metadata_args(meta, args)
            _apply_project_args(args, base_project, raw_args)
            print(
                f"Album: {meta.album or '-'} ({meta.year or '-'}) - "
                f"Artist: {meta.artist or '-'}"
            )
            results = []
            status = 0
            for side, audio, tracks, cuts, candidates in _project_jobs(base_project, args):
                try:
                    result = _run_with_restart(
                        audio, tracks, meta, side, args, candidates, cuts
                    )
                    if result is None:
                        status = 1
                    else:
                        results.append(result)
                except (OSError, RuntimeError, ValueError) as error:
                    print(f"WARNING: Side {side}: {error}")
                    status = 1
            if args.save_project is not None:
                _save_project_results(args.save_project, results, args, base_project)
            return status

        audio_path, csv_path = _resolve_paths(args)
        meta, tracks = parse_csv(csv_path)
        _apply_metadata_args(meta, args)
        groups = group_by_seite(tracks)
        print(
            f"Album: {meta.album or '-'} ({meta.year or '-'}) - "
            f"Artist: {meta.artist or '-'}"
        )
        status = 0
        results = []
        if args.all_sides:
            if "" in groups and len(groups) > 1:
                print("WARNING: Tracks without a side are treated as a separate group.")
            for side, side_tracks in groups.items():
                if not side:
                    print("WARNING: No automatic audio assignment is possible without a side column.")
                    status = 1
                    continue
                audio = find_audio_for_seite(csv_path.parent, side)
                if audio is None:
                    print(f"WARNING: No audio file for side {side} in {csv_path.parent}")
                    status = 1
                    continue
                try:
                    result = _run_with_restart(audio, side_tracks, meta, side, args)
                    if result is None:
                        status = 1
                    else:
                        results.append(result)
                except (OSError, RuntimeError, ValueError) as error:
                    print(f"WARNING: Side {side}: {error}")
                    status = 1
        else:
            assert audio_path is not None
            if args.side is not None:
                if args.side not in groups:
                    print(
                        f"WARNING: Side '{args.side}' was not found in the CSV. "
                        f"Available: {list(groups)}"
                    )
                    return 1
                selected_side = args.side
                selected_tracks = groups[selected_side]
            else:
                if len(groups) != 1:
                    print(
                        f"WARNING: CSV contains {len(groups)} sides ({list(groups)}). "
                        "Please specify --side or use --all."
                    )
                    return 1
                selected_side = next(iter(groups))
                selected_tracks = groups[selected_side]
            result = _run_with_restart(
                audio_path, selected_tracks, meta, selected_side, args
            )
            if result is None:
                status = 1
            else:
                results.append(result)
        if args.save_project is not None:
            _save_project_results(args.save_project, results, args)
        return status
    except KeyboardInterrupt:
        print("\nCancelled.")
        return 130
    except (OSError, RuntimeError, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1


review_tracks = _review_tracks


if __name__ == "__main__":
    raise SystemExit(main())
