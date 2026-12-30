from pathlib import Path

from vinyl_spliter.core import AlbumMeta, Track
from vinyl_spliter.project import ProjectData, load_project, save_project


def test_project_roundtrip_uses_relative_audio_path(tmp_path: Path) -> None:
    audio_path = tmp_path / "audio" / "seite_a.wav"
    audio_path.parent.mkdir()
    audio_path.write_bytes(b"audio")
    project_path = tmp_path / "album.vsplit.json"
    project = ProjectData(
        audio_path=audio_path,
        meta=AlbumMeta(artist="Artist", album="Album"),
        tracks=[Track("Title", 1000, 1, "A", 0, 1000)],
        cuts=[],
        candidates=[500],
        side="A",
        side_states={
            "B": {
                "audio_path": audio_path,
                "tracks": [Track("Other side", 2000, 1, "B")],
                "cuts": [],
                "candidates": [1000],
            }
        },
    )
    save_project(project_path, project)
    loaded = load_project(project_path)
    assert loaded.audio_path == audio_path.resolve()
    assert loaded.meta.artist == "Artist"
    assert loaded.tracks[0].title == "Title"
    assert loaded.tracks[0].start_ms == 0
    assert loaded.candidates == [500]
    assert loaded.side == "A"
    assert loaded.side_states["B"]["tracks"][0].title == "Other side"
    assert loaded.side_states["B"]["audio_path"] == audio_path.resolve()
