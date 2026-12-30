from __future__ import annotations

import argparse
import copy
import sys
from pathlib import Path
from typing import Sequence

from pydub import AudioSegment

from .core import (
    MIN_SILENCE_LEN_MS,
    SEEK_STEP_MS,
    SILENCE_THRESHOLD_DB,
    AlbumMeta,
    Track,
    apply_cuts,
    build_tracks_from_silence,
    choose_cuts,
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
    parser.add_argument("--version", action="version", version="%(prog)s 0.4.0")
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


def _process_side(
    audio_path: Path,
    tracks: Sequence[Track],
    meta: AlbumMeta,
    side_label: str,
    args: argparse.Namespace,
) -> bool:
    require_ffmpeg()
    print(f"\n=== Side {side_label or '(single)'} -> {audio_path.name} ===")
    audio = AudioSegment.from_file(audio_path)
    total_ms = len(audio)
    print(f"Audio length: {fmt_ms(total_ms)}")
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
    local_tracks = copy.deepcopy(list(tracks))
    local_tracks = build_tracks_from_silence(local_tracks, candidates, total_ms)
    cuts = choose_cuts(candidates, local_tracks, total_ms, verbose=True)
    if not args.no_review:
        reviewed = _review_tracks(local_tracks, cuts, total_ms)
        if reviewed is None:
            return False
        local_tracks, cuts = reviewed
    cuts = apply_cuts(local_tracks, cuts, total_ms)

    if not args.no_plot:
        targets = cumulative_targets(local_tracks)
        plot_path = audio_path.with_suffix(".plot.png")
        plot_overview(audio, candidates, cuts, local_tracks, targets, plot_path, side_label)

    output_dir = audio_path.parent / f"{audio_path.stem}_tracks"
    written = export_tracks(audio, local_tracks, cuts, meta, output_dir)
    for path in written:
        print(f"Written: {path}")
    return True


def _run_with_restart(
    audio_path: Path,
    tracks: Sequence[Track],
    meta: AlbumMeta,
    side_label: str,
    args: argparse.Namespace,
) -> bool:
    while True:
        try:
            return _process_side(audio_path, tracks, meta, side_label, args)
        except RestartRequested:
            _prompt_threshold_change(args)


def process_seite(
    audio_path: Path,
    tracks: list[Track],
    meta: AlbumMeta,
    seite_label: str,
    do_plot: bool,
) -> bool:
    args = _argument_parser().parse_args([])
    args.no_plot = not do_plot
    return _run_with_restart(Path(audio_path), tracks, meta, seite_label, args)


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
    args = parser.parse_args(argv)
    try:
        audio_path, csv_path = _resolve_paths(args)
        meta, tracks = parse_csv(csv_path)
        groups = group_by_seite(tracks)
        print(
            f"Album: {meta.album or '-'} ({meta.year or '-'}) - "
            f"Artist: {meta.artist or '-'}"
        )
        status = 0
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
                    _run_with_restart(audio, side_tracks, meta, side, args)
                except (OSError, RuntimeError, ValueError) as error:
                    print(f"WARNING: Side {side}: {error}")
                    status = 1
            return status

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
        _run_with_restart(audio_path, selected_tracks, meta, selected_side, args)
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
