import hashlib
import json
import sqlite3
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import librosa
import numpy as np


SUPPORTED_EXTENSIONS = {
    ".aac",
    ".flac",
    ".m4a",
    ".mp3",
    ".ogg",
    ".opus",
    ".wav",
    ".webm",
    ".wma",
}

KEY_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
MAJOR_PROFILE = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
MINOR_PROFILE = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])


@dataclass
class LibraryTrack:
    path: str
    title: str
    duration: float
    bpm: float
    key: str
    waveform: list[float]
    favorite: bool = False
    play_count: int = 0
    added_at: float = 0.0
    analyzed_at: float = 0.0


def _file_fingerprint(path: Path) -> str:
    stat = path.stat()
    source = f"{path.resolve()}:{stat.st_mtime_ns}:{stat.st_size}".encode("utf-8")
    return hashlib.sha256(source).hexdigest()


def estimate_key(samples: np.ndarray, sample_rate: int) -> str:
    if len(samples) == 0 or float(np.sqrt(np.mean(samples ** 2))) <= 1e-6:
        return ""
    chroma = librosa.feature.chroma_cqt(y=samples, sr=sample_rate)
    profile = np.mean(chroma, axis=1)
    if not np.isfinite(profile).all() or float(np.max(profile)) <= 0:
        return ""
    profile = profile / np.linalg.norm(profile)
    scores = []
    for mode_profile, suffix in ((MAJOR_PROFILE, ""), (MINOR_PROFILE, "m")):
        normalized = mode_profile / np.linalg.norm(mode_profile)
        for root in range(12):
            scores.append((float(np.dot(profile, np.roll(normalized, root))), f"{KEY_NAMES[root]}{suffix}"))
    return max(scores, key=lambda item: item[0])[1]


def analyze_track(path: Path, sample_rate: int = 22050, waveform_points: int = 2400) -> LibraryTrack:
    path = Path(path)
    samples, actual_rate = librosa.load(str(path), sr=sample_rate, mono=True, dtype=np.float32)
    if len(samples) == 0:
        raise ValueError(f"Le fichier est vide : {path}")
    tempo, _ = librosa.beat.beat_track(y=samples, sr=actual_rate)
    if isinstance(tempo, np.ndarray):
        tempo = float(tempo[0]) if tempo.size else 0.0
    bpm = float(tempo or 0.0)
    duration = len(samples) / actual_rate
    chunk = max(1, int(np.ceil(len(samples) / waveform_points)))
    waveform = [
        float(np.max(np.abs(samples[start:start + chunk])))
        for start in range(0, len(samples), chunk)
    ][:waveform_points]
    now = time.time()
    return LibraryTrack(
        path=str(path.resolve()),
        title=path.stem,
        duration=duration,
        bpm=bpm,
        key=estimate_key(samples, actual_rate),
        waveform=waveform,
        added_at=now,
        analyzed_at=now,
    )


class DJLibrary:
    def __init__(self, database_path):
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(self.database_path)
        self.connection.row_factory = sqlite3.Row
        self._create_schema()

    def close(self):
        self.connection.close()

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()

    def _create_schema(self):
        self.connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS tracks (
                path TEXT PRIMARY KEY,
                fingerprint TEXT NOT NULL,
                metadata TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS playlists (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE
            );
            CREATE TABLE IF NOT EXISTS playlist_tracks (
                playlist_id INTEGER NOT NULL,
                path TEXT NOT NULL,
                position INTEGER NOT NULL,
                PRIMARY KEY (playlist_id, path),
                FOREIGN KEY (playlist_id) REFERENCES playlists(id) ON DELETE CASCADE,
                FOREIGN KEY (path) REFERENCES tracks(path) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                path TEXT NOT NULL,
                played_at REAL NOT NULL
            );
            """
        )
        self.connection.commit()

    def upsert(self, track: LibraryTrack, fingerprint: str | None = None) -> LibraryTrack:
        path = Path(track.path)
        metadata = asdict(track)
        metadata["path"] = str(path.resolve())
        self.connection.execute(
            """
            INSERT INTO tracks(path, fingerprint, metadata) VALUES (?, ?, ?)
            ON CONFLICT(path) DO UPDATE SET fingerprint=excluded.fingerprint, metadata=excluded.metadata
            """,
            (
                str(path.resolve()),
                fingerprint or _file_fingerprint(path),
                json.dumps(metadata, ensure_ascii=False),
            ),
        )
        self.connection.commit()
        return LibraryTrack(**metadata)

    def analyze(self, path: Path, force: bool = False) -> LibraryTrack:
        path = Path(path).resolve()
        fingerprint = _file_fingerprint(path)
        row = self.connection.execute(
            "SELECT fingerprint, metadata FROM tracks WHERE path = ?",
            (str(path),),
        ).fetchone()
        if row and not force and row["fingerprint"] == fingerprint:
            return LibraryTrack(**json.loads(row["metadata"]))
        track = analyze_track(path)
        if row:
            previous = LibraryTrack(**json.loads(row["metadata"]))
            track.favorite = previous.favorite
            track.play_count = previous.play_count
            track.added_at = previous.added_at or track.added_at
        return self.upsert(track, fingerprint)

    def import_folder(self, folder: Path, force: bool = False) -> list[LibraryTrack]:
        folder = Path(folder)
        if not folder.is_dir():
            raise ValueError("Le dossier de bibliothèque n'existe pas.")
        paths = sorted(
            path
            for path in folder.rglob("*")
            if path.is_file() and path.suffix.lower() in SUPPORTED_EXTENSIONS
        )
        return [self.analyze(path, force=force) for path in paths]

    def search(self, query: str = "", favorites_only: bool = False) -> list[LibraryTrack]:
        tracks = self.all_tracks()
        query = query.casefold().strip()
        if query:
            tracks = [
                track
                for track in tracks
                if query in track.title.casefold()
                or query in track.key.casefold()
                or query in str(round(track.bpm)).casefold()
            ]
        if favorites_only:
            tracks = [track for track in tracks if track.favorite]
        return tracks

    def all_tracks(self) -> list[LibraryTrack]:
        rows = self.connection.execute(
            "SELECT metadata FROM tracks"
        ).fetchall()
        tracks = [LibraryTrack(**json.loads(row["metadata"])) for row in rows]
        return sorted(tracks, key=lambda track: (not track.favorite, track.title.casefold()))

    def set_favorite(self, path: Path, favorite: bool) -> None:
        track = self.get(path)
        if track is None:
            raise ValueError("Ce morceau n'est pas dans la bibliothèque.")
        track.favorite = bool(favorite)
        self.upsert(track, self._fingerprint_for(path))

    def record_play(self, path: Path) -> None:
        track = self.get(path)
        if track is None:
            raise ValueError("Ce morceau n'est pas dans la bibliothèque.")
        track.play_count += 1
        self.upsert(track, self._fingerprint_for(path))
        self.connection.execute(
            "INSERT INTO history(path, played_at) VALUES (?, ?)",
            (str(Path(path).resolve()), time.time()),
        )
        self.connection.commit()

    def history(self, limit: int = 30) -> list[LibraryTrack]:
        rows = self.connection.execute(
            """
            SELECT DISTINCT t.metadata
            FROM history h
            JOIN tracks t ON t.path = h.path
            ORDER BY h.id DESC
            LIMIT ?
            """,
            (max(1, int(limit)),),
        ).fetchall()
        return [LibraryTrack(**json.loads(row["metadata"])) for row in rows]

    def get(self, path: Path) -> LibraryTrack | None:
        row = self.connection.execute(
            "SELECT metadata FROM tracks WHERE path = ?",
            (str(Path(path).resolve()),),
        ).fetchone()
        return LibraryTrack(**json.loads(row["metadata"])) if row else None

    def create_playlist(self, name: str) -> int:
        name = name.strip()
        if not name:
            raise ValueError("Le nom de la playlist ne peut pas être vide.")
        cursor = self.connection.execute(
            "INSERT INTO playlists(name) VALUES (?)",
            (name,),
        )
        self.connection.commit()
        return int(cursor.lastrowid)

    def playlists(self) -> list[tuple[int, str]]:
        rows = self.connection.execute(
            "SELECT id, name FROM playlists ORDER BY name COLLATE NOCASE"
        ).fetchall()
        return [(int(row["id"]), str(row["name"])) for row in rows]

    def add_to_playlist(self, playlist_id: int, path: Path) -> None:
        if self.get(path) is None:
            raise ValueError("Ce morceau n'est pas dans la bibliothèque.")
        position = self.connection.execute(
            "SELECT COALESCE(MAX(position), -1) + 1 FROM playlist_tracks WHERE playlist_id = ?",
            (int(playlist_id),),
        ).fetchone()[0]
        self.connection.execute(
            "INSERT OR IGNORE INTO playlist_tracks(playlist_id, path, position) VALUES (?, ?, ?)",
            (int(playlist_id), str(Path(path).resolve()), int(position)),
        )
        self.connection.commit()

    def playlist_tracks(self, playlist_id: int) -> list[LibraryTrack]:
        rows = self.connection.execute(
            """
            SELECT t.metadata
            FROM playlist_tracks p
            JOIN tracks t ON t.path = p.path
            WHERE p.playlist_id = ?
            ORDER BY p.position
            """,
            (int(playlist_id),),
        ).fetchall()
        return [LibraryTrack(**json.loads(row["metadata"])) for row in rows]

    def _fingerprint_for(self, path: Path) -> str:
        row = self.connection.execute(
            "SELECT fingerprint FROM tracks WHERE path = ?",
            (str(Path(path).resolve()),),
        ).fetchone()
        return str(row["fingerprint"]) if row else _file_fingerprint(Path(path))
