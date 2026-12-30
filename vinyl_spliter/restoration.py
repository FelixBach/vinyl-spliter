from __future__ import annotations

import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .core import require_ffmpeg


@dataclass
class RestorationSettings:
    noise_reduction_enabled: bool = False
    declick_enabled: bool = False
    noise_reduction: float = 12.0
    noise_floor: float = -50.0
    declick_threshold: float = 2.0
    declick_window: float = 55.0
    declick_overlap: float = 75.0

    def any_enabled(self) -> bool:
        return self.noise_reduction_enabled or self.declick_enabled

    def validate(self) -> None:
        if not 0.01 <= self.noise_reduction <= 97:
            raise ValueError("Noise reduction must be between 0.01 and 97.")
        if not -80 <= self.noise_floor <= -20:
            raise ValueError("Noise floor must be between -80 and -20 dB.")
        if not 1 <= self.declick_threshold <= 100:
            raise ValueError("Declick threshold must be between 1 and 100.")
        if not 10 <= self.declick_window <= 100:
            raise ValueError("Declick window must be between 10 and 100 ms.")
        if not 50 <= self.declick_overlap <= 95:
            raise ValueError("Declick overlap must be between 50 and 95 percent.")

    def filter_chain(self) -> str:
        self.validate()
        filters: list[str] = []
        if self.declick_enabled:
            filters.append(
                "adeclick="
                f"t={self.declick_threshold:g}:w={self.declick_window:g}:"
                f"o={self.declick_overlap:g}:a=2:b=2"
            )
        if self.noise_reduction_enabled:
            filters.append(
                "afftdn="
                f"nr={self.noise_reduction:g}:nf={self.noise_floor:g}:nt=vinyl"
            )
        if not filters:
            raise ValueError("Enable at least noise reduction or declicking.")
        return ",".join(filters)


def _ffmpeg_time_to_ms(value: str) -> int | None:
    try:
        hours, minutes, seconds = value.split(":")
        return round((int(hours) * 3600 + int(minutes) * 60 + float(seconds)) * 1000)
    except (TypeError, ValueError):
        return None


def _run_with_progress(
    command: list[str],
    duration_ms: int | None,
    progress_callback: Callable[[int], None],
) -> subprocess.CompletedProcess:
    process = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    output: list[str] = []
    last_progress = -1

    def read_output() -> None:
        nonlocal last_progress
        if process.stdout is None:
            return
        for line in process.stdout:
            output.append(line)
            key, separator, value = line.strip().partition("=")
            if not separator:
                continue
            elapsed_ms: int | None = None
            if key == "out_time_ms":
                try:
                    elapsed_ms = max(0, round(float(value) / 1000))
                except ValueError:
                    pass
            elif key == "out_time":
                elapsed_ms = _ffmpeg_time_to_ms(value)
            if elapsed_ms is None or not duration_ms:
                continue
            progress = min(100, max(0, round(elapsed_ms * 100 / duration_ms)))
            if progress != last_progress:
                last_progress = progress
                progress_callback(progress)

    reader = threading.Thread(target=read_output, daemon=True)
    reader.start()
    timed_out = False
    try:
        returncode = process.wait(timeout=3600)
    except subprocess.TimeoutExpired:
        timed_out = True
        process.kill()
        returncode = process.wait()
    reader.join(timeout=10)
    if timed_out:
        raise RuntimeError("Restoration took too long.")
    return subprocess.CompletedProcess(command, returncode, stdout="", stderr="".join(output))


def restore_audio(
    input_path: Path,
    output_path: Path,
    settings: RestorationSettings,
    *,
    start_ms: int | None = None,
    end_ms: int | None = None,
    total_ms: int | None = None,
    progress_callback: Callable[[int], None] | None = None,
) -> Path:
    input_path = Path(input_path).expanduser().resolve()
    output_path = Path(output_path).expanduser().resolve()
    if not input_path.is_file():
        raise FileNotFoundError(f"Audio file not found: {input_path}")
    if start_ms is not None or end_ms is not None:
        start = max(0, int(start_ms or 0))
        if end_ms is not None and end_ms <= start:
            raise ValueError("The preview end position must be after the start.")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    command = [
        require_ffmpeg(),
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
    ]
    duration_ms: int | None = None
    if progress_callback is not None:
        command.extend(["-progress", "pipe:1", "-nostats"])
        if total_ms is not None:
            start = max(0, int(start_ms or 0))
            end = int(end_ms) if end_ms is not None else int(total_ms)
            duration_ms = max(1, end - start)
    if start_ms is not None:
        command.extend(["-ss", f"{max(0, start_ms) / 1000:.3f}"])
    command.extend(["-i", str(input_path), "-vn", "-map_metadata", "-1"])
    if end_ms is not None:
        duration = max(0, end_ms - (start_ms or 0)) / 1000
        command.extend(["-t", f"{duration:.3f}"])
    command.extend(["-af", settings.filter_chain(), "-c:a", "pcm_s16le", str(output_path)])
    reported_progress = -1

    def report_progress(value: int) -> None:
        nonlocal reported_progress
        if value != reported_progress:
            reported_progress = value
            progress_callback(value)

    try:
        if progress_callback is None:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=3600,
                check=False,
            )
        else:
            result = _run_with_progress(command, duration_ms, report_progress)
    except subprocess.TimeoutExpired as error:
        raise RuntimeError("Restoration took too long.") from error
    if result.returncode != 0:
        details = [
            line.strip()
            for line in result.stderr.splitlines()
            if line.strip()
            and not line.startswith(("out_time=", "out_time_ms=", "progress="))
        ]
        message = details[-1] if details else f"ffmpeg exit code {result.returncode}"
        raise RuntimeError(f"Restoration with ffmpeg failed: {message}")
    if not output_path.is_file():
        raise RuntimeError("ffmpeg did not create a restored audio file.")
    if progress_callback is not None:
        report_progress(100)
    return output_path
