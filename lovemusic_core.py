import os
import shutil
import subprocess
from pathlib import Path

import yt_dlp

DOWNLOAD_DIR = Path("downloads")
DOWNLOAD_DIR.mkdir(exist_ok=True)
EDITED_DIR = DOWNLOAD_DIR / "edited"
EDITED_DIR.mkdir(exist_ok=True)

AUDIO_FILE_TYPES = [
    ("Fichiers audio", "*.mp3 *.wav *.m4a *.aac *.flac *.ogg *.opus *.wma *.webm"),
    ("Tous les fichiers", "*.*"),
]

AUDIO_EXTENSIONS = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wma", ".webm"}

FORMATS = {
    "1": {
        "name": "MP3 (audio)",
        "postprocessors": [{
            "key": "FFmpegExtractAudio",
            "preferredcodec": "mp3",
            "preferredquality": "192"
        }],
        "format": "bestaudio/best"
    },
    "2": {
        "name": "WAV (audio haute qualité)",
        "postprocessors": [{
            "key": "FFmpegExtractAudio",
            "preferredcodec": "wav"
        }],
        "format": "bestaudio/best"
    },
    "3": {
        "name": "MP4 vidéo + audio",
        "postprocessors": [],
        "format": "bestvideo+bestaudio/best"
    },
    "4": {
        "name": "WEBM vidéo",
        "postprocessors": [],
        "format": "best"
    }
}


def resolve_ffmpeg_location():
    ffmpeg_env = os.getenv("FFMPEG_PATH")
    candidates = []

    if ffmpeg_env:
        candidates.append(Path(ffmpeg_env))

    if shutil.which("ffmpeg") and shutil.which("ffprobe"):
        return None

    candidates.extend([
        Path.cwd() / "ffmpeg" / "bin",
        Path.cwd() / "ffmpeg",
        Path("C:/ffmpeg/bin"),
        Path("C:/Program Files/ffmpeg/bin"),
        Path.home() / "scoop" / "apps" / "ffmpeg" / "current" / "bin",
    ])

    for folder in candidates:
        ffmpeg_exe = folder / "ffmpeg.exe"
        ffprobe_exe = folder / "ffprobe.exe"
        if ffmpeg_exe.exists() and ffprobe_exe.exists():
            return str(folder)

    return None


def get_ffmpeg_command():
    ffmpeg_location = resolve_ffmpeg_location()

    if ffmpeg_location:
        return str(Path(ffmpeg_location) / "ffmpeg.exe")

    if shutil.which("ffmpeg") and shutil.which("ffprobe"):
        return "ffmpeg"

    return None


def ensure_ffmpeg_available():
    ffmpeg_command = get_ffmpeg_command()
    if ffmpeg_command is None:
        raise RuntimeError(
            "ffmpeg/ffprobe introuvables. Installe FFmpeg ou définis FFMPEG_PATH vers le dossier bin."
        )
    return ffmpeg_command


def build_output_path(source_path, suffix, extension=None):
    source_path = Path(source_path)
    target_extension = extension or source_path.suffix.lstrip(".") or "mp3"
    return EDITED_DIR / f"{source_path.stem}_{suffix}.{target_extension}"


def run_ffmpeg_command(command):
    process = subprocess.run(command, capture_output=True, text=True)
    if process.returncode != 0:
        message = process.stderr.strip() or process.stdout.strip() or "Erreur ffmpeg inconnue"
        raise RuntimeError(message)


def get_media_info(url):
    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
    }

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        return ydl.extract_info(url, download=False)


def _snapshot_download_files():
    return {path.resolve() for path in DOWNLOAD_DIR.glob("**/*") if path.is_file()}


def download_media(url, selected_format):
    config = FORMATS[selected_format]
    ffmpeg_location = resolve_ffmpeg_location()
    before = _snapshot_download_files()

    ydl_opts = {
        "format": config["format"],
        "outtmpl": str(DOWNLOAD_DIR / "%(title)s.%(ext)s"),
        "noplaylist": True,
        "postprocessors": config["postprocessors"],
        "quiet": False,
        "no_warnings": True,
    }

    if ffmpeg_location:
        ydl_opts["ffmpeg_location"] = ffmpeg_location

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        ydl.download([url])

    after = _snapshot_download_files()
    new_files = list(after - before)
    if not new_files:
        return None

    return max(new_files, key=lambda path: path.stat().st_mtime)


def trim_audio_segment(source_path, ffmpeg_command, start_time, end_time):
    output_path = build_output_path(source_path, "cut", "mp3")
    command = [
        ffmpeg_command,
        "-y",
        "-ss",
        str(start_time),
        "-to",
        str(end_time),
        "-i",
        str(source_path),
        "-vn",
        "-codec:a",
        "libmp3lame",
        str(output_path),
    ]
    run_ffmpeg_command(command)
    return output_path


def convert_audio_file_to_mp3(source_path, ffmpeg_command, bitrate="192k"):
    output_path = build_output_path(source_path, "mp3", "mp3")
    command = [
        ffmpeg_command,
        "-y",
        "-i",
        str(source_path),
        "-vn",
        "-codec:a",
        "libmp3lame",
        "-b:a",
        bitrate,
        str(output_path),
    ]
    run_ffmpeg_command(command)
    return output_path


def apply_audio_volume(source_path, ffmpeg_command, multiplier):
    output_path = build_output_path(source_path, "volume")
    command = [
        ffmpeg_command,
        "-y",
        "-i",
        str(source_path),
        "-filter:a",
        f"volume={multiplier}",
        str(output_path),
    ]
    run_ffmpeg_command(command)
    return output_path


def build_atempo_filter(speed):
    filters = []
    remaining = float(speed)

    while remaining > 2.0:
        filters.append("atempo=2.0")
        remaining /= 2.0

    while remaining < 0.5:
        filters.append("atempo=0.5")
        remaining /= 0.5

    filters.append(f"atempo={remaining:.4f}")
    return ",".join(filters)


def apply_audio_speed(source_path, ffmpeg_command, speed):
    output_path = build_output_path(source_path, "speed")
    command = [
        ffmpeg_command,
        "-y",
        "-i",
        str(source_path),
        "-filter:a",
        build_atempo_filter(speed),
        str(output_path),
    ]
    run_ffmpeg_command(command)
    return output_path


def normalize_audio_file(source_path, ffmpeg_command):
    output_path = build_output_path(source_path, "normalized")
    command = [
        ffmpeg_command,
        "-y",
        "-i",
        str(source_path),
        "-filter:a",
        "loudnorm",
        str(output_path),
    ]
    run_ffmpeg_command(command)
    return output_path


def merge_audio_paths(file_paths, ffmpeg_command):
    concat_file = EDITED_DIR / "concat_list.txt"
    output_path = EDITED_DIR / "merged_audio.mp3"

    with open(concat_file, "w", encoding="utf-8") as file_handle:
        for file_path in file_paths:
            normalized_path = str(Path(file_path).resolve()).replace("'", "'\\''")
            file_handle.write(f"file '{normalized_path}'\n")

    command = [
        ffmpeg_command,
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(concat_file),
        "-c:a",
        "libmp3lame",
        str(output_path),
    ]

    try:
        run_ffmpeg_command(command)
        return output_path
    finally:
        try:
            concat_file.unlink()
        except OSError:
            pass
