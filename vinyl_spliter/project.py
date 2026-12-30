from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .restoration import RestorationSettings
from .core import (
    MIN_SILENCE_LEN_MS,
    SEEK_STEP_MS,
    SILENCE_THRESHOLD_DB,
    AlbumMeta,
    Track,
)


PROJECT_VERSION = 1


@dataclass
class ProjectData:
    audio_path: Path | None = None
    meta: AlbumMeta = field(default_factory=AlbumMeta)
    tracks: list[Track] = field(default_factory=list)
    cuts: list[int] = field(default_factory=list)
    candidates: list[int] = field(default_factory=list)
    threshold_db: float = SILENCE_THRESHOLD_DB
    min_silence_len_ms: int = MIN_SILENCE_LEN_MS
    seek_step_ms: int = SEEK_STEP_MS
    zoom: float = 1.0
    position_ms: int = 0
    side: str = ""
    side_states: dict[str, dict[str, Any]] = field(default_factory=dict)
    restoration: RestorationSettings = field(default_factory=RestorationSettings)


def _audio_path_for_json(audio_path: Path | None, project_path: Path) -> str | None:
    if audio_path is None:
        return None
    absolute = audio_path.expanduser().resolve()
    try:
        return str(absolute.relative_to(project_path.parent.resolve()))
    except ValueError:
        return str(absolute)


def _audio_path_from_json(value: Any, project_path: Path) -> Path | None:
    if not value:
        return None
    path = Path(str(value)).expanduser()
    if not path.is_absolute():
        path = project_path.parent / path
    return path.resolve()


def _current_side_state(project: ProjectData) -> dict[str, Any]:
    return {
        "audio_path": project.audio_path,
        "tracks": list(project.tracks),
        "cuts": list(project.cuts),
        "candidates": list(project.candidates),
    }


def _side_state_for_json(state: dict[str, Any], project_path: Path) -> dict[str, Any]:
    return {
        "audio_path": _audio_path_for_json(state.get("audio_path"), project_path),
        "tracks": [
            asdict(track) if isinstance(track, Track) else track
            for track in state.get("tracks", [])
        ],
        "cuts": list(state.get("cuts", [])),
        "candidates": list(state.get("candidates", [])),
    }


def _side_state_from_json(state: dict[str, Any], project_path: Path) -> dict[str, Any]:
    return {
        "audio_path": _audio_path_from_json(state.get("audio_path"), project_path),
        "tracks": [Track(**item) for item in state.get("tracks", [])],
        "cuts": [int(value) for value in state.get("cuts", [])],
        "candidates": [int(value) for value in state.get("candidates", [])],
    }


def project_to_dict(project: ProjectData, project_path: Path) -> dict[str, Any]:
    side_states = dict(project.side_states)
    if project.tracks or project.audio_path is not None or project.cuts:
        side_states[project.side] = _current_side_state(project)
    return {
        "version": PROJECT_VERSION,
        "audio_path": _audio_path_for_json(project.audio_path, project_path),
        "meta": asdict(project.meta),
        "tracks": [asdict(track) for track in project.tracks],
        "cuts": list(project.cuts),
        "candidates": list(project.candidates),
        "side_states": {
            side: _side_state_for_json(state, project_path)
            for side, state in side_states.items()
        },
        "restoration": asdict(project.restoration),
        "silence": {
            "threshold_db": project.threshold_db,
            "min_silence_len_ms": project.min_silence_len_ms,
            "seek_step_ms": project.seek_step_ms,
        },
        "view": {
            "zoom": project.zoom,
            "position_ms": project.position_ms,
            "side": project.side,
        },
    }


def save_project(path: Path, project: ProjectData) -> Path:
    path = Path(path).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = project_to_dict(project, path)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    os.replace(temporary, path)
    return path


def load_project(path: Path) -> ProjectData:
    path = Path(path).expanduser().resolve()
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    if payload.get("version") != PROJECT_VERSION:
        raise ValueError(f"Unsupported project version: {payload.get('version')!r}")
    meta_data = payload.get("meta") or {}
    meta = AlbumMeta(
        artist=meta_data.get("artist"),
        album_artist=meta_data.get("album_artist"),
        album=meta_data.get("album"),
        year=meta_data.get("year"),
    )
    tracks = [Track(**item) for item in payload.get("tracks", [])]
    silence_data = payload.get("silence") or {}
    view_data = payload.get("view") or {}
    side_states = {
        str(side): _side_state_from_json(state, path)
        for side, state in (payload.get("side_states") or {}).items()
    }
    restoration_data = payload.get("restoration") or {}
    restoration = RestorationSettings(
        **{
            key: value
            for key, value in restoration_data.items()
            if key in RestorationSettings.__dataclass_fields__
        }
    )
    return ProjectData(
        audio_path=_audio_path_from_json(payload.get("audio_path"), path),
        meta=meta,
        tracks=tracks,
        cuts=[int(value) for value in payload.get("cuts", [])],
        candidates=[int(value) for value in payload.get("candidates", [])],
        threshold_db=float(silence_data.get("threshold_db", SILENCE_THRESHOLD_DB)),
        min_silence_len_ms=int(
            silence_data.get("min_silence_len_ms", MIN_SILENCE_LEN_MS)
        ),
        seek_step_ms=int(silence_data.get("seek_step_ms", SEEK_STEP_MS)),
        zoom=float(view_data.get("zoom", 1.0)),
        position_ms=int(view_data.get("position_ms", 0)),
        side=str(view_data.get("side", "")),
        side_states=side_states,
        restoration=restoration,
    )
