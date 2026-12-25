import argparse
import json
import mimetypes
import os
import threading
import time
from collections import defaultdict, deque
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from lovemusic_core import AUDIO_EXTENSIONS, DOWNLOAD_DIR, download_media, get_media_info


ROOT = Path(__file__).resolve().parent
WEB_DIR = ROOT / "web"
MAX_REQUEST_BYTES = 32 * 1024
MAX_CONCURRENT_DOWNLOADS = max(1, int(os.getenv("MAX_CONCURRENT_DOWNLOADS", "2")))
MAX_DOWNLOADS_PER_HOUR = max(1, int(os.getenv("MAX_DOWNLOADS_PER_HOUR", "20")))
MAX_MEDIA_SECONDS = max(1, int(os.getenv("MAX_MEDIA_SECONDS", "1200")))
TRUST_CLOUDFLARE_PROXY = os.getenv("TRUST_CLOUDFLARE_PROXY", "").casefold() in {
    "1",
    "true",
    "yes",
}
ALLOWED_MEDIA_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
}
ACTIVE_DOWNLOADS: set[str] = set()
DOWNLOAD_LOCK = threading.Lock()
DOWNLOAD_SEMAPHORE = threading.BoundedSemaphore(MAX_CONCURRENT_DOWNLOADS)
REQUEST_HISTORY: dict[str, deque[float]] = defaultdict(deque)
RATE_LIMIT_LOCK = threading.Lock()


def validate_media_url(value):
    url = str(value or "").strip()
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("Fournis un lien HTTP ou HTTPS valide.")
    host = (parsed.hostname or "").casefold().rstrip(".")
    if host not in ALLOWED_MEDIA_HOSTS:
        raise ValueError("Pour le serveur public, seul un lien YouTube est accepté.")
    if host == "youtube.com" or host.endswith(".youtube.com"):
        path = parsed.path.rstrip("/")
        if host == "music.youtube.com" and path not in ("/watch", "/playlist"):
            raise ValueError("Le lien YouTube n'est pas une vidéo ou une playlist.")
        if host == "youtu.be" or host != "youtu.be" and path != "/watch":
            return url
        if "v" not in parse_qs(parsed.query):
            raise ValueError("Le lien YouTube ne contient pas d'identifiant de vidéo.")
    return url


def media_info(url):
    info = get_media_info(url)
    duration = float(info.get("duration") or 0)
    if duration and duration > MAX_MEDIA_SECONDS:
        raise ValueError(
            f"Le média dépasse la durée autorisée de {MAX_MEDIA_SECONDS // 60} minutes."
        )
    return {
        "title": str(info.get("title") or "Média sans titre"),
        "uploader": str(info.get("uploader") or info.get("channel") or ""),
        "duration": duration,
        "thumbnail": str(info.get("thumbnail") or ""),
    }


def consume_download_slot(client_id):
    now = time.monotonic()
    cutoff = now - 3600
    with RATE_LIMIT_LOCK:
        history = REQUEST_HISTORY[client_id]
        while history and history[0] < cutoff:
            history.popleft()
        if len(history) >= MAX_DOWNLOADS_PER_HOUR:
            return False
        history.append(now)
        return True


def library_items():
    items = []
    for path in DOWNLOAD_DIR.rglob("*"):
        if not path.is_file() or path.suffix.casefold() not in AUDIO_EXTENSIONS:
            continue
        relative = path.resolve().relative_to(DOWNLOAD_DIR.resolve())
        if relative.parts[0] == "base_sounds" or "sequencer_samples" in relative.parts:
            continue
        stat = path.stat()
        items.append(
            {
                "name": path.stem,
                "filename": path.name,
                "relative_path": str(relative).replace("\\", "/"),
                "extension": path.suffix.casefold().lstrip("."),
                "size": stat.st_size,
                "modified": stat.st_mtime,
                "url": f"/media/{relative.as_posix()}",
            }
        )
    return sorted(items, key=lambda item: item["modified"], reverse=True)


def resolve_download_result(output_path, url, selected_format):
    if output_path is not None:
        return output_path
    info = media_info(url)
    expected_extension = ".mp3" if selected_format == "1" else ".wav"
    candidates = [
        path
        for path in DOWNLOAD_DIR.glob(f"*{expected_extension}")
        if path.stem == info["title"]
    ]
    if not candidates:
        raise RuntimeError(
            "Le fichier existe peut-être déjà, mais il est introuvable dans downloads."
        )
    return max(candidates, key=lambda path: path.stat().st_mtime)


class LoveMusicWebHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(WEB_DIR), **kwargs)

    def end_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Cache-Control", "no-store" if self.path.startswith("/api/") else "no-cache")
        super().end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/library":
            self._send_json(200, {"items": library_items()})
            return
        if parsed.path == "/api/health":
            self._send_json(200, {"ok": True})
            return
        if parsed.path.startswith("/media/"):
            self._serve_media(parsed.path)
            return
        super().do_GET()

    def do_HEAD(self):
        parsed = urlparse(self.path)
        if parsed.path.startswith("/media/"):
            self._serve_media(parsed.path, head_only=True)
            return
        super().do_HEAD()

    def do_POST(self):
        parsed = urlparse(self.path)
        if parsed.path not in ("/api/media/info", "/api/download"):
            self._send_error_json(404, "Endpoint introuvable.")
            return
        try:
            content_length = int(self.headers.get("Content-Length", "0"))
            if content_length <= 0 or content_length > MAX_REQUEST_BYTES:
                raise ValueError("Requête vide ou trop volumineuse.")
            payload = json.loads(self.rfile.read(content_length).decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("Le corps JSON doit être un objet.")
            url = validate_media_url(payload.get("url"))
            client_id = self.client_address[0]
            if TRUST_CLOUDFLARE_PROXY:
                client_id = self.headers.get("CF-Connecting-IP", "").strip() or client_id
            if not consume_download_slot(client_id):
                self._send_error_json(
                    429,
                    f"Limite atteinte : {MAX_DOWNLOADS_PER_HOUR} requêtes par heure.",
                )
                return
            if parsed.path == "/api/media/info":
                self._send_json(200, {"media": media_info(url)})
                return

            selected_format = str(payload.get("format") or "1")
            if selected_format not in ("1", "2"):
                raise ValueError("Le format web doit être MP3 ou WAV.")
            if not DOWNLOAD_SEMAPHORE.acquire(blocking=False):
                self._send_error_json(
                    503,
                    "Le serveur de conversion est occupé. Réessaie dans quelques instants.",
                )
                return
            with DOWNLOAD_LOCK:
                if url in ACTIVE_DOWNLOADS:
                    DOWNLOAD_SEMAPHORE.release()
                    raise RuntimeError("Ce téléchargement est déjà en cours.")
                ACTIVE_DOWNLOADS.add(url)
            try:
                media_info(url)
                output_path = download_media(url, selected_format)
            finally:
                try:
                    with DOWNLOAD_LOCK:
                        ACTIVE_DOWNLOADS.discard(url)
                finally:
                    DOWNLOAD_SEMAPHORE.release()
            output_path = resolve_download_result(output_path, url, selected_format)
            relative = output_path.resolve().relative_to(DOWNLOAD_DIR.resolve())
            self._send_json(
                201,
                {
                    "item": {
                        "name": output_path.stem,
                        "filename": output_path.name,
                        "relative_path": str(relative).replace("\\", "/"),
                        "extension": output_path.suffix.casefold().lstrip("."),
                        "url": f"/media/{relative.as_posix()}",
                    }
                },
            )
        except json.JSONDecodeError:
            self._send_error_json(400, "Le corps de la requête n'est pas un JSON valide.")
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            self._send_error_json(400, str(exc))
        except Exception as exc:
            self.log_error("Erreur serveur: %s", exc)
            self._send_error_json(502, f"Téléchargement impossible : {exc}")

    def _serve_media(self, request_path, head_only=False):
        try:
            requested = Path(unquote(request_path.removeprefix("/media/")))
            if requested.is_absolute() or ".." in requested.parts:
                raise ValueError("Chemin audio invalide.")
            path = (DOWNLOAD_DIR / requested).resolve()
            downloads = DOWNLOAD_DIR.resolve()
            if downloads not in path.parents or not path.is_file():
                raise FileNotFoundError
            if path.suffix.casefold() not in AUDIO_EXTENSIONS:
                raise ValueError("Type de fichier non pris en charge.")
            size = path.stat().st_size
            range_header = self.headers.get("Range")
            start, end = 0, size - 1
            if range_header and range_header.startswith("bytes="):
                start_text, separator, end_text = range_header.removeprefix("bytes=").partition("-")
                if separator:
                    start = int(start_text or "0")
                    end = int(end_text or str(size - 1))
                if start < 0 or end < start or start >= size:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.end_headers()
                    return
                end = min(end, size - 1)
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            else:
                self.send_response(200)
            self.send_header(
                "Content-Type",
                mimetypes.guess_type(path.name)[0] or "application/octet-stream",
            )
            self.send_header("Content-Length", str(end - start + 1))
            self.send_header("Accept-Ranges", "bytes")
            self.end_headers()
            if not head_only:
                with path.open("rb") as media:
                    media.seek(start)
                    remaining = end - start + 1
                    while remaining and (chunk := media.read(min(64 * 1024, remaining))):
                        self.wfile.write(chunk)
                        remaining -= len(chunk)
        except (FileNotFoundError, OSError, ValueError):
            self._send_error_json(404, "Fichier audio introuvable.")

    def _send_json(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_error_json(self, status, message):
        self._send_json(status, {"error": str(message)})


def run(host="127.0.0.1", port=8000):
    server = ThreadingHTTPServer((host, port), LoveMusicWebHandler)
    print(f"LoveMusic Web sur http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def main():
    parser = argparse.ArgumentParser(description="Serveur local LoveMusic Web")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    arguments = parser.parse_args()
    run(arguments.host, arguments.port)


if __name__ == "__main__":
    main()
