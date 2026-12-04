from __future__ import annotations

import hashlib
import json
import math
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import unicodedata
import uuid
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

from flask import Flask, jsonify, render_template, request, send_file
from werkzeug.utils import secure_filename


ROOT = Path(__file__).resolve().parent
# Recursos do programa (templates, static, vendor): na versão empacotada ficam dentro do pacote.
RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", ROOT))
FROZEN = bool(getattr(sys, "frozen", False))
DEFAULT_APP_VERSION = "1.2.0"


def _load_app_version() -> str:
    version_file = RESOURCE_DIR / "VERSION"
    try:
        if version_file.is_file():
            raw = version_file.read_text(encoding="utf-8").strip().lstrip("vV")
            if raw:
                return raw
    except OSError:
        pass
    return DEFAULT_APP_VERSION


APP_VERSION = _load_app_version()
DOWNLOAD_MAX_HEIGHT = 480  # qualidade máxima do download do YouTube (usada só para marcar os lances)


def default_data_dir() -> Path:
    """Pasta onde ficam vídeos baixados, exportações e temporários.

    HANDCUT_DATA_DIR (variável de ambiente) tem prioridade. Na versão empacotada é a pasta
    Videos/Handcut do usuário. Com `python app.py` continua sendo a pasta do projeto.
    """
    custom = os.environ.get("HANDCUT_DATA_DIR")
    if custom:
        return Path(custom).expanduser()
    if FROZEN:
        return Path.home() / "Videos" / "Handcut"
    return ROOT


DATA_DIR = default_data_dir()
MEDIA_DIR = DATA_DIR / "media"
EXPORT_DIR = DATA_DIR / "exports"
TEMP_DIR = DATA_DIR / "temp"
MARKINGS_DIR = DATA_DIR / "markings"
for directory in (MEDIA_DIR, EXPORT_DIR, TEMP_DIR, MARKINGS_DIR):
    directory.mkdir(parents=True, exist_ok=True)

# ffmpeg, ffprobe e deno ficam na pasta "vendor" do pacote. Colocá-la no começo do PATH faz o
# app e o yt-dlp acharem as ferramentas sem configuração.
TOOLS_DIR = Path(os.environ.get("HANDCUT_TOOLS_DIR") or RESOURCE_DIR / "vendor")
if TOOLS_DIR.is_dir():
    os.environ["PATH"] = str(TOOLS_DIR) + os.pathsep + os.environ.get("PATH", "")
# Sem isso, cada chamada ao ffmpeg/yt-dlp abriria uma janela de terminal no app empacotado.
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
LOG_FILE = DATA_DIR / "handcut.log"

app = Flask(__name__, template_folder=str(RESOURCE_DIR / "templates"),
            static_folder=str(RESOURCE_DIR / "static"))
app.config["MAX_CONTENT_LENGTH"] = 30 * 1024 * 1024 * 1024
ALLOWED_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "[::1]"}


def _extract_host_name(host_header: str) -> str:
    host = (host_header or "").strip().lower()
    if host.startswith("["):
        end = host.find("]")
        return host[:end + 1] if end != -1 else host
    return host.partition(":")[0]


def _is_allowed_local_request() -> bool:
    """Restringe requisições HTTP ao host local e protege rotas mutantes contra CSRF."""
    if request.host and _extract_host_name(request.host) not in ALLOWED_LOCAL_HOSTS:
        return False
    if request.method not in {"POST", "PUT", "DELETE", "PATCH"}:
        return True
    sec_fetch_site = (request.headers.get("Sec-Fetch-Site") or "").strip().lower()
    if sec_fetch_site and sec_fetch_site not in {"same-origin", "none"}:
        return False
    origin = (request.headers.get("Origin") or "").strip()
    if origin:
        if origin.lower() == "null":
            return False
        parsed = urlparse(origin)
        if (
            parsed.scheme not in {"http", "https"}
            or (parsed.hostname or "").lower() not in {"127.0.0.1", "localhost", "::1"}
            or parsed.netloc.lower() != request.host.lower()
        ):
            return False
    return True


@app.before_request
def _enforce_local_origin():
    if not _is_allowed_local_request():
        return jsonify(error="Origem da requisição não autorizada."), 403


@app.after_request
def _apply_security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    return response


jobs: dict[str, dict] = {}
jobs_lock = threading.Lock()
MAX_COMPLETED_JOBS = 100
media_lock = threading.Lock()
active_media: dict[str, Path] = {}
media_names: dict[str, str] = {}
# Vídeos baixados do YouTube: guarda o link e a maior altura disponível, para a exportação
# poder baixar de novo só os trechos marcados em qualidade maior que a de edição (480p).
media_sources: dict[str, dict] = {}
MAX_REMOTE_HEIGHT = 1080
DOWNLOAD_TIMEOUT_SECONDS = 2 * 60 * 60
PROGRESS_LOG_INTERVAL_SECONDS = 30  # how often a long export prints its speed in the terminal
# Vídeo de encerramento (logo animado) colado no fim de toda exportação. Fica em static/, que o
# build.py já inclui no pacote. Para exportar sem ele, troque ADD_OUTRO para False.
ADD_OUTRO = True
OUTRO_FILE = RESOURCE_DIR / "static" / "videos" / "outro.mp4"
# Duração (em segundos) da transição para preto no fim do último lance, antes do encerramento.
OUTRO_FADE_SECONDS = 0.5
EXPORT_RETENTION_SECONDS = 72 * 60 * 60  # janela de 72h exibida em "Disponíveis para baixar"
GITHUB_RELEASES_API_URL = "https://api.github.com/repos/mateusfb1103/handcut/releases/latest"
GITHUB_RELEASES_PAGE_URL = "https://github.com/mateusfb1103/handcut/releases/latest"
GITHUB_ALLOWED_RELEASE_PREFIX = "https://github.com/mateusfb1103/handcut/"
VERSION_CHECK_TIMEOUT_SECONDS = 3.0
VERSION_CHECK_CACHE_TTL_SECONDS = 6 * 60 * 60
VERSION_CHECK_ERROR_TTL_SECONDS = 5 * 60

version_check_lock = threading.Lock()
_version_check_state: dict = {
    "checked_at": 0.0,
    "ttl": 0.0,
    "status": "idle",
    "latest_version": None,
    "release_url": GITHUB_RELEASES_PAGE_URL,
    "download_url": GITHUB_RELEASES_PAGE_URL,
    "event": None,
}


def parse_version(raw: str | None) -> tuple[tuple[int, ...], tuple[tuple[int, int | str], ...]] | None:
    """Converte uma string de versão (ex.: 'v1.2.0', '1.3.0-beta.1') para tupla comparável."""
    if not raw or not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    if cleaned.lower().startswith("v"):
        cleaned = cleaned[1:]
    cleaned = cleaned.split("+", 1)[0]
    match = re.fullmatch(r"(\d+(?:\.\d+)*)(?:-([0-9A-Za-z.-]+))?", cleaned)
    if not match:
        return None
    core_parts = [int(part) for part in match.group(1).split(".")]
    while len(core_parts) < 3:
        core_parts.append(0)
    prerelease_raw = match.group(2)
    if not prerelease_raw:
        prerelease: tuple[tuple[int, int | str], ...] = ()
    else:
        tokens: list[tuple[int, int | str]] = []
        for token in prerelease_raw.split("."):
            if token.isdigit():
                tokens.append((0, int(token)))
            else:
                tokens.append((1, token.lower()))
        prerelease = tuple(tokens)
    return tuple(core_parts), prerelease


def is_newer_version(latest: str | None, current: str | None) -> bool:
    """Retorna True se `latest` for estritamente mais nova que `current`."""
    parsed_latest = parse_version(latest)
    parsed_current = parse_version(current)
    if parsed_latest is None or parsed_current is None:
        return False
    latest_core, latest_pre = parsed_latest
    current_core, current_pre = parsed_current
    max_len = max(len(latest_core), len(current_core))
    latest_padded = latest_core + (0,) * (max_len - len(latest_core))
    current_padded = current_core + (0,) * (max_len - len(current_core))
    if latest_padded != current_padded:
        return latest_padded > current_padded
    if not latest_pre and not current_pre:
        return False
    if not latest_pre and current_pre:
        return True
    if latest_pre and not current_pre:
        return False
    return latest_pre > current_pre


def _safe_release_url(url: str | None, fallback: str = GITHUB_RELEASES_PAGE_URL) -> str:
    candidate = str(url or "").strip()
    if candidate.startswith(GITHUB_ALLOWED_RELEASE_PREFIX):
        return candidate
    return fallback


def fetch_latest_release(timeout: float = VERSION_CHECK_TIMEOUT_SECONDS) -> dict | None:
    """Consulta a GitHub Releases API (latest) com timeout curto e sem propagar falhas de rede."""
    req = urllib.request.Request(
        GITHUB_RELEASES_API_URL,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"Handcut/{APP_VERSION}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            payload = json.loads(response.read(256 * 1024).decode("utf-8", errors="replace"))
    except (OSError, urllib.error.URLError, ValueError, TimeoutError):
        return None
    if not isinstance(payload, dict) or payload.get("draft") or payload.get("prerelease"):
        return None
    raw_tag = str(payload.get("tag_name") or "").strip()
    if parse_version(raw_tag) is None:
        return None
    latest_version = raw_tag.lstrip("vV")
    release_url = _safe_release_url(payload.get("html_url"), GITHUB_RELEASES_PAGE_URL)
    download_url = release_url
    for asset in payload.get("assets") or []:
        if not isinstance(asset, dict):
            continue
        name = str(asset.get("name") or "").lower()
        if name.endswith(".exe"):
            download_url = _safe_release_url(asset.get("browser_download_url"), release_url)
            break
    return {
        "latest_version": latest_version,
        "release_url": release_url,
        "download_url": download_url,
    }


def reset_version_check_cache() -> None:
    with version_check_lock:
        _version_check_state.update({
            "checked_at": 0.0,
            "ttl": 0.0,
            "status": "idle",
            "latest_version": None,
            "release_url": GITHUB_RELEASES_PAGE_URL,
            "download_url": GITHUB_RELEASES_PAGE_URL,
            "event": None,
        })


def _format_version_check_payload(state: dict) -> dict:
    status = state.get("status") or "offline"
    latest = state.get("latest_version") if status == "ok" else None
    checked = status == "ok" and latest is not None
    return {
        "current_version": APP_VERSION,
        "latest_version": latest,
        "update_available": is_newer_version(latest, APP_VERSION) if checked else False,
        "release_url": state.get("release_url") or GITHUB_RELEASES_PAGE_URL,
        "download_url": state.get("download_url") or GITHUB_RELEASES_PAGE_URL,
        "checked": checked,
        "status": status,
    }


def get_version_check_status(*, force: bool = False, wait: bool = True) -> dict:
    """Consulta assíncrona e cacheada da última versão disponível (falha silenciosa se offline)."""
    now = time.monotonic()
    event_to_wait: threading.Event | None = None
    start_worker = False

    with version_check_lock:
        fresh = (
            not force
            and _version_check_state["status"] in {"ok", "offline"}
            and (now - _version_check_state["checked_at"]) < _version_check_state["ttl"]
        )
        if fresh:
            return _format_version_check_payload(_version_check_state)

        existing_event = _version_check_state.get("event")
        if existing_event is not None and not existing_event.is_set():
            event_to_wait = existing_event
        else:
            event_to_wait = threading.Event()
            _version_check_state["event"] = event_to_wait
            if _version_check_state["status"] == "idle":
                _version_check_state["status"] = "pending"
            start_worker = True

    if start_worker:
        def _worker(done_event: threading.Event) -> None:
            try:
                info = fetch_latest_release(timeout=VERSION_CHECK_TIMEOUT_SECONDS)
            except Exception:
                info = None
            finished_at = time.monotonic()
            with version_check_lock:
                if info:
                    _version_check_state.update({
                        "checked_at": finished_at,
                        "ttl": VERSION_CHECK_CACHE_TTL_SECONDS,
                        "status": "ok",
                        "latest_version": info["latest_version"],
                        "release_url": info["release_url"],
                        "download_url": info["download_url"],
                    })
                else:
                    _version_check_state.update({
                        "checked_at": finished_at,
                        "ttl": VERSION_CHECK_ERROR_TTL_SECONDS,
                        "status": "offline",
                        "latest_version": None,
                        "release_url": GITHUB_RELEASES_PAGE_URL,
                        "download_url": GITHUB_RELEASES_PAGE_URL,
                    })
                done_event.set()

        threading.Thread(target=_worker, args=(event_to_wait,), daemon=True).start()

    if wait and event_to_wait is not None:
        event_to_wait.wait(timeout=VERSION_CHECK_TIMEOUT_SECONDS + 0.5)

    with version_check_lock:
        return _format_version_check_payload(_version_check_state)


def run(command: list[str], *, timeout: int | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=True,
                          creationflags=NO_WINDOW)


def probe(path: Path) -> dict:
    result = run([
        "ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height",
        "-of", "json", str(path),
    ], timeout=60)
    data = json.loads(result.stdout)
    duration = float(data.get("format", {}).get("duration", 0))
    video = next((stream for stream in data.get("streams", []) if stream.get("codec_type") == "video"), {})
    if duration <= 0 or not video:
        raise ValueError("Não encontrei uma faixa de vídeo válida nesse arquivo.")
    return {"duration": duration, "width": video.get("width"), "height": video.get("height")}


def probe_streams(path: Path) -> tuple[dict, dict | None]:
    """Dados da faixa de vídeo (tamanho, fps) e da faixa de áudio (None se o vídeo não tem áudio)."""
    result = run([
        "ffprobe", "-v", "error", "-show_entries",
        "stream=codec_type,width,height,avg_frame_rate,time_base,sample_rate,channels", "-of", "json", str(path),
    ], timeout=60)
    streams = json.loads(result.stdout).get("streams", [])
    video = next((stream for stream in streams if stream.get("codec_type") == "video"), {})
    audio = next((stream for stream in streams if stream.get("codec_type") == "audio"), None)
    return video, audio


STANDARD_FPS = [(24000, 1001), (24, 1), (25, 1), (30000, 1001), (30, 1), (50, 1), (60000, 1001), (60, 1)]


def standard_fps(rate: str) -> str:
    """Taxa de quadros "redonda" (ex.: 60000/1001) a partir da taxa média medida pelo ffprobe.

    A média medida pode vir como uma fração esquisita (ex.: 183480/3061 em vídeos de 59,94 fps),
    que não serve para o encerramento: ele precisa de uma taxa padrão.
    """
    try:
        num, den = rate.split("/")
        value = int(num) / int(den)
    except (ValueError, ZeroDivisionError):
        return "30/1"
    if value <= 0:
        return "30/1"
    best = min(STANDARD_FPS, key=lambda item: abs(item[0] / item[1] - value))
    if abs(best[0] / best[1] - value) / value < 0.02:
        return f"{best[0]}/{best[1]}"
    return f"{max(1, round(value))}/1"


def make_outro_part(job_id: str, reference: Path, work_dir: Path) -> Path | None:
    """Prepara o encerramento com os mesmos parâmetros dos lances (tamanho, fps, áudio).

    Os lances são juntados com "-c copy" (sem reencodar), então o encerramento precisa ter
    exatamente o mesmo formato deles. `reference` é o último lance já exportado. Se algo der
    errado, devolve None e a exportação segue sem o encerramento (o motivo vai para o log).
    """
    if not OUTRO_FILE.is_file():
        export_log(job_id, f"encerramento não encontrado em {OUTRO_FILE}; exportando sem ele")
        return None
    try:
        video, audio = probe_streams(reference)
        width, height = int(video["width"]), int(video["height"])
        fps = standard_fps(video.get("avg_frame_rate") or "")
        # Escala de tempo do vídeo (ex.: 1/15360 -> 15360). Se for diferente da dos lances, o FFmpeg
        # novo calcula a duração errada na junção (o encerramento aparecia minutos depois do fim).
        timescale_args: list[str] = []
        numerator, _, denominator = str(video.get("time_base", "")).partition("/")
        if numerator == "1" and denominator.isdigit() and int(denominator) > 0:
            timescale_args = ["-video_track_timescale", denominator]
        part = work_dir / "part-outro.mp4"
        command = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(OUTRO_FILE)]
        if audio:
            # Os lances têm áudio: o encerramento recebe um silêncio com o mesmo formato de áudio.
            channels = int(audio.get("channels") or 2)
            rate = int(audio.get("sample_rate") or 44100)
            layout = "mono" if channels == 1 else "stereo"
            command += ["-f", "lavfi", "-i", f"anullsrc=r={rate}:cl={layout}"]
        command += ["-map", "0:v:0"]
        if audio:
            command += ["-map", "1:a:0"]
        # Cabe o encerramento (16:9) no tamanho dos lances; a sobra fica preta, como o fundo dele.
        command += [
            "-vf", (f"fps={fps},scale={width}:{height}:force_original_aspect_ratio=decrease,"
                    f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black,setsar=1"),
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
            *timescale_args,
        ]
        if audio:
            command += ["-c:a", "aac", "-b:a", "128k", "-ar", str(rate), "-ac", str(channels), "-shortest"]
        else:
            command += ["-an"]
        command += ["-movflags", "+faststart", str(part)]
        run(command, timeout=120)
        return part
    except Exception as exc:
        detail = (getattr(exc, "stderr", "") or str(exc)).strip()[-300:]
        export_log(job_id, f"não consegui preparar o encerramento ({detail}); exportando sem ele")
        return None


def add_job(kind: str) -> str:
    job_id = uuid.uuid4().hex
    with jobs_lock:
        jobs[job_id] = {
            "id": job_id,
            "kind": kind,
            "status": "processing",
            "message": "Preparando…",
            "created_at": time.monotonic(),
        }
        if len(jobs) > MAX_COMPLETED_JOBS:
            finished_ids = [
                jid for jid, item in jobs.items()
                if item.get("status") in {"done", "error"}
            ]
            if len(finished_ids) > 50:
                finished_ids.sort(key=lambda jid: jobs[jid].get("created_at", 0.0))
                for jid in finished_ids[:-50]:
                    jobs.pop(jid, None)
    return job_id


def finish_job(job_id: str, **values) -> None:
    with jobs_lock:
        if job_id in jobs:
            jobs[job_id].update(values)


def run_download_command(job_id: str, command: list[str]) -> None:
    """Run yt-dlp while forwarding its latest progress line to the browser UI."""
    process = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        creationflags=NO_WINDOW,
        # O yt-dlp escreveria acentos na codificação do Windows (cp1252) e o app os leria como "�".
        env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"},
    )
    output: queue.Queue[str | None] = queue.Queue()

    def read_output() -> None:
        assert process.stdout is not None
        for line in process.stdout:
            output.put(line.rstrip())
        output.put(None)

    reader = threading.Thread(target=read_output, daemon=True)
    reader.start()
    deadline = time.monotonic() + DOWNLOAD_TIMEOUT_SECONDS
    recent_lines: list[str] = []
    while True:
        if time.monotonic() >= deadline:
            process.kill()
            process.wait()
            raise TimeoutError("O download excedeu o limite de 2 horas e foi encerrado.")
        try:
            line = output.get(timeout=0.5)
        except queue.Empty:
            if process.poll() is not None:
                break
            continue
        if line is None:
            break
        if not line:
            continue
        recent_lines.append(line)
        recent_lines = recent_lines[-30:]
        # yt-dlp writes progress using carriage returns or separate lines. With
        # --newline each update can be shown directly by the browser's polling UI.
        finish_job(job_id, message=line[:240])

    return_code = process.wait()
    reader.join(timeout=1)
    if return_code:
        raise RuntimeError("\n".join(recent_lines) or f"yt-dlp encerrou com código {return_code}.")


def ytdlp_prefix() -> list[str]:
    """Comando base do yt-dlp.

    Prefere o yt-dlp(.exe) da pasta de dados do usuário, que pode ser atualizado pelo botão
    "Atualizar yt-dlp"; ele é copiado do pacote (vendor) na primeira vez. Sem ele, usa o
    módulo Python do ambiente (modo de desenvolvimento).
    """
    name = "yt-dlp.exe" if os.name == "nt" else "yt-dlp"
    bundled, local = TOOLS_DIR / name, DATA_DIR / "bin" / name
    if bundled.exists() and not local.exists():
        local.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(bundled, local)
    return [str(local)] if local.exists() else [sys.executable, "-m", "yt_dlp"]


ALLOWED_COOKIE_BROWSERS = {"", "firefox"}  # "" = sem cookies (padrão)


def cookie_args(browser: str) -> list[str]:
    """Argumentos do yt-dlp para usar os cookies do navegador escolhido (só o Firefox funciona no Windows)."""
    return ["--cookies-from-browser", browser] if browser in ALLOWED_COOKIE_BROWSERS - {""} else []


def youtube_error_message(detail: str, default: str) -> str:
    """Mensagem amigável para os erros mais comuns do yt-dlp; senão devolve `default`."""
    if "This video is not available" in detail:
        return (
            "O YouTube não disponibilizou este vídeo para o download. Verifique se o link abre "
            "no navegador deste computador. Vídeos privados, restritos por idade ou região, "
            "ou que exigem login podem não ser acessíveis pelo link."
        )
    if "Sign in to confirm" in detail:
        return (
            "O YouTube bloqueou o download por suspeita de acesso automatizado (comum em algumas redes). "
            "Escolha \"Firefox\" em \"Cookies do navegador\" (você precisa estar logado no YouTube nele) "
            "ou tente de outra rede, como os dados móveis do celular."
        )
    return default


def ytdlp_version() -> str:
    try:
        return run(ytdlp_prefix() + ["--version"], timeout=60).stdout.strip() or "desconhecida"
    except Exception:
        return "desconhecida"


def update_ytdlp_worker(job_id: str) -> None:
    try:
        prefix = ytdlp_prefix()
        if prefix[0] == sys.executable:  # modo de desenvolvimento: atualiza pelo pip
            command = [sys.executable, "-m", "pip", "install", "-U", "yt-dlp[default]"]
        else:
            command = prefix + ["-U"]
        run_download_command(job_id, command)
        version = ytdlp_version()
        finish_job(job_id, status="done", message=f"yt-dlp atualizado. Versão instalada: {version}.",
                   version=version)
    except (RuntimeError, TimeoutError) as exc:
        finish_job(job_id, status="error", message="Não consegui atualizar o yt-dlp.",
                   detail=str(exc).strip()[-600:])
    except Exception as exc:
        finish_job(job_id, status="error", message=str(exc))


def best_available_height(info_files, fallback: int) -> int:
    """Maior altura de vídeo que o YouTube oferece (até MAX_REMOTE_HEIGHT), lida do info.json."""
    heights: list[int] = []
    for info_file in info_files:
        try:
            data = json.loads(info_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for item in data.get("formats") or []:
            height = item.get("height")
            if isinstance(height, int) and item.get("vcodec") not in (None, "none"):
                heights.append(height)
    return min(max(heights + [fallback]), MAX_REMOTE_HEIGHT)


def read_youtube_title(info_files) -> str | None:
    """Extrai o título original do vídeo a partir do .info.json do yt-dlp, se disponível."""
    for info_file in info_files:
        try:
            data = json.loads(info_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        title = str(data.get("title") or "").strip()
        if title:
            return title
    return None


def read_youtube_id(info_files) -> str | None:
    """Extrai o identificador único do vídeo do YouTube a partir do .info.json."""
    for info_file in info_files:
        try:
            data = json.loads(info_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        vid_id = str(data.get("id") or "").strip()
        if vid_id:
            return vid_id
    return None


def compute_video_key(*, original_name: str, file_size: int | None = None,
                      duration: float | None = None, youtube_id: str | None = None) -> str:
    """Gera uma chave determinística para persistir/restaurar marcações do mesmo vídeo."""
    if youtube_id and youtube_id.strip():
        raw = f"youtube:{youtube_id.strip()}"
    else:
        base = Path(original_name).name.strip().lower()
        norm_name = unicodedata.normalize("NFKD", base).encode("ascii", "ignore").decode("ascii")
        size_val = max(0, int(file_size or 0))
        dur_val = round(max(0.0, float(duration or 0.0)), 1)
        raw = f"file:{norm_name}:{size_val}:{dur_val:.1f}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _markings_path(video_key: str) -> Path | None:
    if not isinstance(video_key, str) or not re.fullmatch(r"[0-9a-f]{16,64}", video_key):
        return None
    resolved_dir = MARKINGS_DIR.resolve()
    candidate = (MARKINGS_DIR / f"{video_key}.json").resolve()
    if candidate.parent != resolved_dir:
        return None
    return candidate


def normalize_saved_markings(payload: object) -> dict:
    """Valida e normaliza lances (com nome e ordem) e períodos de análise para persistência."""
    if not isinstance(payload, dict):
        raise ValueError("Dados de marcações inválidos.")
    raw_clips = payload.get("clips", [])
    raw_periods = payload.get("analysis_periods", [])
    if not isinstance(raw_clips, list) or not isinstance(raw_periods, list):
        raise ValueError("Lances e períodos precisam ser listas.")

    clips: list[dict] = []
    for item in raw_clips:
        if not isinstance(item, dict):
            raise ValueError("Um dos lances informados é inválido.")
        try:
            start, end = float(item["start"]), float(item["end"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("Um dos lances possui tempo inválido.") from exc
        if not math.isfinite(start) or not math.isfinite(end) or start < 0 or end <= start:
            raise ValueError("Um dos lances possui intervalo inválido.")
        raw_name = item.get("name")
        clean_name = str(raw_name).strip()[:80] if isinstance(raw_name, str) and raw_name.strip() else None
        clips.append({
            "start": round(start, 3),
            "end": round(end, 3),
            "auto": bool(item.get("auto", False)),
            "name": clean_name,
        })

    periods: list[dict] = []
    for item in raw_periods:
        if not isinstance(item, dict):
            raise ValueError("Um dos períodos de análise informados é inválido.")
        try:
            start, end = float(item["start"]), float(item["end"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("Um dos períodos de análise possui tempo inválido.") from exc
        if not math.isfinite(start) or not math.isfinite(end) or start < 0 or end <= start:
            raise ValueError("Um dos períodos de análise possui intervalo inválido.")
        periods.append({"start": round(start, 3), "end": round(end, 3)})
    periods.sort(key=lambda p: (p["start"], p["end"]))

    video_name = payload.get("video_name")
    clean_video_name = str(video_name).strip()[:180] if isinstance(video_name, str) and video_name.strip() else None
    return {
        "has_custom_order": bool(payload.get("has_custom_order", False)) and len(clips) > 1,
        "clips": clips,
        "analysis_periods": periods,
        "video_name": clean_video_name,
    }


def load_markings(video_key: str) -> dict:
    """Lê as marcações salvas de um vídeo, ou devolve estrutura vazia caso não existam."""
    empty = {
        "video_key": video_key,
        "has_custom_order": False,
        "clips": [],
        "analysis_periods": [],
        "updated_at": None,
    }
    path = _markings_path(video_key)
    if path is None or not path.is_file():
        return empty
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        normalized = normalize_saved_markings(raw)
        return {
            "video_key": video_key,
            "has_custom_order": normalized["has_custom_order"],
            "clips": normalized["clips"],
            "analysis_periods": normalized["analysis_periods"],
            "updated_at": raw.get("updated_at"),
        }
    except (OSError, ValueError):
        return empty


def save_markings(video_key: str, payload: object) -> dict:
    """Persiste atomicamente lances e períodos de análise em MARKINGS_DIR (apaga se ambos vazios)."""
    path = _markings_path(video_key)
    if path is None:
        raise ValueError("Identificador de vídeo inválido.")
    normalized = normalize_saved_markings(payload)
    if not normalized["clips"] and not normalized["analysis_periods"]:
        path.unlink(missing_ok=True)
        return {
            "saved": True,
            "cleared": True,
            "clip_count": 0,
            "period_count": 0,
            "updated_at": None,
        }
    MARKINGS_DIR.mkdir(parents=True, exist_ok=True)
    updated_at = round(time.time(), 3)
    record = {
        "version": 1,
        "video_key": video_key,
        "video_name": normalized["video_name"],
        "updated_at": updated_at,
        "has_custom_order": normalized["has_custom_order"],
        "clips": normalized["clips"],
        "analysis_periods": normalized["analysis_periods"],
    }
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    return {
        "saved": True,
        "cleared": False,
        "clip_count": len(normalized["clips"]),
        "period_count": len(normalized["analysis_periods"]),
        "updated_at": updated_at,
    }


def export_filename_prefix(raw_name: str | None, fallback_path: Path | None = None) -> str:
    """Gera um prefixo ASCII seguro baseado no nome do vídeo original para o arquivo exportado."""
    source = (raw_name or "").strip()
    if source.lower().endswith((".mp4", ".webm", ".mkv", ".mov", ".avi")):
        source = Path(source).stem
    if not source and fallback_path is not None:
        source = fallback_path.stem
    ascii_text = unicodedata.normalize("NFKD", source).encode("ascii", "ignore").decode("ascii")
    safe = secure_filename(ascii_text).strip("._-")[:60].rstrip("._-")
    return safe or "video"


def download_sections(job_id: str, url: str, plan: list[tuple[int, float, float]], height: int,
                      work_dir: Path, cookies_browser: str = "") -> dict[int, Path]:
    """Baixa do YouTube só os trechos do plano, em até `height` p. Devolve {índice do lance: arquivo}."""
    output_template = str(work_dir / "sec-%(section_start)010.3f.%(ext)s")
    command = ytdlp_prefix() + cookie_args(cookies_browser) + [
               "--no-playlist", "--newline", "--retries", "3", "--fragment-retries", "3",
               "--extractor-retries", "2", "--socket-timeout", "30", "-f",
               f"bv*[vcodec^=avc1][height<={height}]/bv*[height<={height}]",
               "-S", f"vcodec:h264,res:{height}", "-o", output_template]
    for _, start, end in plan:
        command += ["--download-sections", f"*{start:.3f}-{end:.3f}"]
    run_download_command(job_id, command + ["--", url])
    files = {}
    for path in work_dir.glob("sec-*"):
        if path.suffix.lower() in {".mp4", ".webm", ".mkv"}:
            try:
                files[float(path.stem[4:])] = path
            except ValueError:
                continue
    result: dict[int, Path] = {}
    for index, start, _ in plan:
        near = min(files, key=lambda value: abs(value - start), default=None)
        if near is None or abs(near - start) > 0.5:
            raise RuntimeError(f"O yt-dlp não entregou o trecho do lance {index}.")
        result[index] = files[near]
    return result


def download_worker(job_id: str, url: str, cookies_browser: str = "") -> None:
    try:
        # Use the same interpreter as the running app so yt-dlp and its EJS
        # companion package come from the environment installed by requirements.txt.
        prefix = ytdlp_prefix()
        # Nome só com ASCII (sem o título): acentos no caminho quebravam a junção no Windows.
        output_template = str(MEDIA_DIR / f"download-{job_id}-%(id)s.%(ext)s")
        # Só vídeo (sem áudio), no máximo 480p: download e edição mais rápidos.
        command = prefix + cookie_args(cookies_browser) + [
            "--no-playlist", "--newline", "--retries", "3", "--fragment-retries", "3",
            "--extractor-retries", "2", "--file-access-retries", "2", "--socket-timeout", "30",
            "--write-info-json", "-f",
            f"bv*[vcodec^=avc1][height<={DOWNLOAD_MAX_HEIGHT}]/bv*[height<={DOWNLOAD_MAX_HEIGHT}]",
            "-S", f"vcodec:h264,res:{DOWNLOAD_MAX_HEIGHT}",
            "-o", output_template, "--", url,
        ]
        run_download_command(job_id, command)
        candidates = sorted(MEDIA_DIR.glob(f"download-{job_id}-*"), key=lambda item: item.stat().st_mtime, reverse=True)
        video = next((item for item in candidates if item.suffix.lower() in {".mp4", ".webm"}), None)
        if not video:
            raise RuntimeError("O download terminou, mas não encontrei o arquivo de vídeo.")
        info = probe(video)
        info_files = list(MEDIA_DIR.glob(f"download-{job_id}-*.info.json"))
        max_height = best_available_height(info_files, int(info.get("height") or 0))
        yt_title = read_youtube_title(info_files)
        yt_id = read_youtube_id(info_files)
        video_key = compute_video_key(
            original_name=yt_title or video.name,
            file_size=video.stat().st_size,
            duration=info["duration"],
            youtube_id=yt_id,
        )
        with media_lock:
            active_media[job_id] = video
            media_names[job_id] = yt_title or video.stem
            media_sources[job_id] = {"url": url, "max_height": max_height, "cookies": cookies_browser}
        finish_job(
            job_id, status="done", message="Vídeo baixado e pronto para marcar.", media_id=job_id,
            name=video.name, max_height=max_height, video_key=video_key,
            saved_markings=load_markings(video_key), **info,
        )
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or exc.stdout or "").strip()[-1200:]
        message = youtube_error_message(
            detail, "Falha no download pelo yt-dlp. Confira o link e as mensagens de diagnóstico abaixo.")
        finish_job(job_id, status="error", message=message, detail=detail)
    except TimeoutError as exc:
        finish_job(job_id, status="error", message=str(exc))
    except RuntimeError as exc:
        detail = str(exc).strip()[-1200:]
        message = youtube_error_message(
            detail, "O yt-dlp encerrou o download com erro. Veja a última mensagem abaixo.")
        finish_job(job_id, status="error", message=message, detail=detail)
    except Exception as exc:
        finish_job(job_id, status="error", message=str(exc))


@app.get("/")
def index():
    return render_template("index.html", data_dir=str(DATA_DIR), app_version=APP_VERSION)


@app.post("/api/open-path")
def open_path():
    """Abre um vídeo do computador onde ele está, sem copiar (usado pelo seletor nativo da janela)."""
    raw = str((request.json or {}).get("path", "")).strip().strip('"')
    path = Path(raw)
    if not raw or not path.is_absolute() or not path.is_file():
        return jsonify(error="Não encontrei esse arquivo no computador."), 400
    if path.suffix.lower() not in {".mp4", ".webm"}:
        return jsonify(error="Formato não suportado. Use .mp4 ou .webm."), 400
    try:
        info = probe(path)
    except Exception as exc:
        return jsonify(error=f"Não consegui abrir esse vídeo: {exc}"), 400
    media_id = uuid.uuid4().hex
    with media_lock:
        active_media[media_id] = path
        media_names[media_id] = path.stem
    video_key = compute_video_key(
        original_name=path.name,
        file_size=path.stat().st_size,
        duration=info["duration"],
    )
    return jsonify(
        media_id=media_id, name=path.name, video_key=video_key,
        saved_markings=load_markings(video_key), **info,
    )


def tree_size(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    return sum(item.stat().st_size for item in path.rglob("*") if item.is_file())


def format_size(size: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}".replace(".", ",")
        size /= 1024


@app.get("/api/maintenance")
def maintenance():
    sizes = {name: sum(tree_size(item) for item in folder.iterdir())
             for name, folder in (("media", MEDIA_DIR), ("exports", EXPORT_DIR), ("temp", TEMP_DIR))}
    return jsonify(app_version=APP_VERSION, ytdlp_version=ytdlp_version(), data_dir=str(DATA_DIR),
                   used=format_size(sum(sizes.values())), **sizes)


@app.get("/api/version-check")
def version_check():
    wait = str(request.args.get("wait", "1")).strip().lower() not in {"0", "false", "no"}
    force = str(request.args.get("force", "0")).strip().lower() in {"1", "true", "yes"}
    return jsonify(get_version_check_status(force=force, wait=wait))


@app.post("/api/update-ytdlp")
def update_ytdlp():
    job_id = add_job("update")
    threading.Thread(target=update_ytdlp_worker, args=(job_id,), daemon=True).start()
    return jsonify(job_id=job_id), 202


def active_export_job_ids() -> set[str]:
    with jobs_lock:
        return {
            job["id"]
            for job in jobs.values()
            if job.get("kind") == "export" and job.get("status") == "processing"
        }


def is_busy_export_file(filename: str, busy_job_ids: set[str] | None = None) -> bool:
    ids = active_export_job_ids() if busy_job_ids is None else busy_job_ids
    if not ids:
        return False
    lower = filename.lower()
    for job_id in ids:
        short = job_id[:8].lower()
        if lower == f"lances-{short}.mp4" or lower.endswith(f"-{short}.mp4"):
            return True
    return False


def list_recent_exports(*, now: float | None = None,
                        max_age_seconds: int = EXPORT_RETENTION_SECONDS) -> list[dict]:
    """Lista os vídeos exportados nas últimas 72h, do mais antigo para o mais recente."""
    ref_now = time.time() if now is None else float(now)
    cutoff = ref_now - max_age_seconds
    busy_ids = active_export_job_ids()
    if not EXPORT_DIR.is_dir():
        return []
    entries: list[tuple[float, str, dict]] = []
    for item in EXPORT_DIR.iterdir():
        if not item.is_file() or item.suffix.lower() != ".mp4":
            continue
        if is_busy_export_file(item.name, busy_ids):
            continue
        try:
            stat = item.stat()
        except OSError:
            continue
        if stat.st_mtime < cutoff:
            continue
        entries.append((
            stat.st_mtime,
            item.name,
            {
                "name": item.name,
                "size_bytes": stat.st_size,
                "size": format_size(stat.st_size),
                "created_at": round(stat.st_mtime, 3),
                "expires_at": round(stat.st_mtime + max_age_seconds, 3),
                "download_url": f"/api/exports/{item.name}",
            },
        ))
    entries.sort(key=lambda row: (row[0], row[1]))
    return [row[2] for row in entries]


@app.post("/api/cleanup")
def cleanup():
    """Apaga temporários, vídeos baixados (menos o que está aberto) e vídeos exportados."""
    with media_lock:
        keep_path = active_media.get((request.json or {}).get("keep_media_id"))
    with jobs_lock:
        running = [job for job in jobs.values() if job.get("status") == "processing"]
    busy_prefixes = tuple(f"download-{job['id']}-" for job in running if job["kind"] == "download")
    busy_dirs = {job["id"] for job in running if job["kind"] == "export"}
    freed = removed = 0

    def delete(item: Path) -> None:
        nonlocal freed, removed
        try:
            size = tree_size(item)
            shutil.rmtree(item) if item.is_dir() else item.unlink()
            freed, removed = freed + size, removed + 1
        except OSError:
            pass  # arquivo em uso (comum no Windows): fica para a próxima limpeza

    for item in list(TEMP_DIR.iterdir()):
        if item.name not in busy_dirs:
            delete(item)
    for item in list(MEDIA_DIR.iterdir()):
        if item.name.startswith(busy_prefixes) and busy_prefixes:
            continue
        if keep_path and item.name.startswith(keep_path.stem) and keep_path.parent == MEDIA_DIR:
            continue
        delete(item)
        with media_lock:
            for media_id, path in list(active_media.items()):
                if path == item:
                    active_media.pop(media_id, None)
                    media_names.pop(media_id, None)
                    media_sources.pop(media_id, None)
    for item in list(EXPORT_DIR.iterdir()):
        if is_busy_export_file(item.name, busy_dirs):
            continue
        delete(item)
    return jsonify(removed=removed, freed=format_size(freed))


@app.post("/api/upload")
def upload():
    uploaded = request.files.get("video")
    if not uploaded or not uploaded.filename:
        return jsonify(error="Selecione um arquivo .mp4 ou .webm."), 400
    suffix = Path(uploaded.filename).suffix.lower()
    if suffix not in {".mp4", ".webm"}:
        return jsonify(error="Formato não suportado. Use .mp4 ou .webm."), 400
    filename = secure_filename(Path(uploaded.filename).stem) or "video"
    path = MEDIA_DIR / f"{filename}-{uuid.uuid4().hex[:8]}{suffix}"
    uploaded.save(path)
    try:
        info = probe(path)
    except Exception as exc:
        path.unlink(missing_ok=True)
        return jsonify(error=f"Não consegui abrir esse vídeo: {exc}"), 400
    media_id = uuid.uuid4().hex
    with media_lock:
        active_media[media_id] = path
        media_names[media_id] = Path(uploaded.filename).stem
    video_key = compute_video_key(
        original_name=uploaded.filename,
        file_size=path.stat().st_size,
        duration=info["duration"],
    )
    return jsonify(
        media_id=media_id, name=path.name, video_key=video_key,
        saved_markings=load_markings(video_key), **info,
    )


@app.post("/api/download")
def download():
    url = (request.json or {}).get("url", "").strip()
    cookies_browser = str((request.json or {}).get("cookies", "")).strip().lower()
    if cookies_browser not in ALLOWED_COOKIE_BROWSERS:
        return jsonify(error="Navegador de cookies não suportado."), 400
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    youtube_host = host in {"youtu.be", "youtube.com", "youtube-nocookie.com"} or host.endswith(".youtube.com") or host.endswith(".youtube-nocookie.com")
    if parsed.scheme not in {"http", "https"} or not youtube_host:
        return jsonify(error="Informe um link válido do YouTube."), 400
    job_id = add_job("download")
    threading.Thread(target=download_worker, args=(job_id, url, cookies_browser), daemon=True).start()
    return jsonify(job_id=job_id), 202


@app.get("/api/jobs/<job_id>")
def get_job(job_id: str):
    with jobs_lock:
        job = jobs.get(job_id)
    if not job:
        return jsonify(error="Tarefa não encontrada."), 404
    return jsonify(job)


@app.get("/api/media/<media_id>")
def media(media_id: str):
    with media_lock:
        path = active_media.get(media_id)
    if not path or not path.exists():
        return jsonify(error="Vídeo não encontrado."), 404
    return send_file(path, conditional=True)


def fmt_time(seconds: float) -> str:
    seconds = int(round(seconds))
    return f"{seconds // 3600}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"


def export_log(job_id: str, text: str, kind: str = "export") -> None:
    """Linha de diagnóstico no terminal (python app.py) e no arquivo handcut.log da pasta de dados."""
    line = f"[{kind} {job_id[:8]}] {text}"
    print(line, flush=True)
    try:
        if LOG_FILE.exists() and LOG_FILE.stat().st_size > 2_000_000:
            LOG_FILE.write_text("", encoding="utf-8")
        with LOG_FILE.open("a", encoding="utf-8") as handle:
            handle.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {line}\n")
    except OSError:
        pass


def run_ffmpeg(command: list[str], *, job_id: str, content_seconds: float, base_done: float,
               total_content: float, label: str, timeout: int = 60 * 60 * 4) -> float:
    """Run FFmpeg with live progress. Returns the elapsed wall-clock seconds.

    FFmpeg's `-progress` output tells how much video was produced so far. It feeds the
    progress bar (by seconds of video, not by number of lances) and a diagnostic line in
    the terminal at most every 30 s showing the current and the average speed.
    """
    command = command[:1] + ["-nostdin", "-progress", "pipe:1", "-nostats"] + command[1:]
    started = time.perf_counter()
    process = subprocess.Popen(
        command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW,
    )
    error_lines: list[str] = []

    def read_errors() -> None:
        assert process.stderr is not None
        error_lines.extend(process.stderr)

    error_reader = threading.Thread(target=read_errors, daemon=True)
    error_reader.start()
    last_log_time, last_log_pos = started, 0.0
    assert process.stdout is not None
    for line in process.stdout:
        now = time.perf_counter()
        if now - started > timeout:
            process.kill()
            process.wait()
            raise TimeoutError("A exportação excedeu o tempo limite e foi encerrada.")
        key, _, value = line.strip().partition("=")
        if key not in {"out_time_us", "out_time_ms"} or not value.lstrip("-").isdigit():
            continue
        position = max(0.0, int(value) / 1_000_000)  # both keys are in microseconds
        done = min(base_done + position, total_content)
        finish_job(job_id, message=f"Processando {label}… {fmt_time(done)} de {fmt_time(total_content)}",
                   progress=round(done / total_content * 90))
        if now - last_log_time >= PROGRESS_LOG_INTERVAL_SECONDS:
            current = (position - last_log_pos) / (now - last_log_time)
            average = position / (now - started)
            export_log(job_id, f"{label}: {fmt_time(position)} de {fmt_time(content_seconds)} | "
                               f"velocidade atual {current:.1f}x | média {average:.1f}x")
            last_log_time, last_log_pos = now, position
    return_code = process.wait()
    error_reader.join(timeout=2)
    if return_code:
        raise subprocess.CalledProcessError(return_code, command, stderr="".join(error_lines))
    return time.perf_counter() - started


def export_worker(job_id: str, media_path: Path, segments: list[dict], margin: float,
                  resolution: str = "original", source: dict | None = None,
                  source_name: str | None = None, media_info: dict | None = None) -> None:
    work_dir = TEMP_DIR / job_id
    work_dir.mkdir(parents=True, exist_ok=True)
    try:
        info = media_info or probe(media_path)
        duration = info["duration"]
        # "480" ou "720" reduz a altura do vídeo; "original" não mexe. Nunca amplia.
        target_height = int(resolution) if resolution.isdigit() else 0
        source_height = int(info.get("height") or 0)
        scale_args = ["-vf", f"scale=-2:{target_height}"] if 0 < target_height < source_height else []
        output_label = f"{target_height}p" if scale_args else f"original ({source_height}p)"
        # Vídeo do YouTube editado em 480p: se a saída pedida é maior, baixa de novo só os trechos.
        remote_height = 0
        if source:
            best = max(int(source["max_height"]), source_height)
            wanted = best if resolution == "original" else min(int(resolution), best)
            if wanted > source_height:
                remote_height, scale_args = wanted, []
                output_label = f"{wanted}p (trechos baixados de novo do YouTube)"
        plan: list[tuple[int, float, float]] = []
        for index, segment in enumerate(segments, 1):
            start = max(0.0, float(segment["start"]) - margin)
            end = min(duration, float(segment["end"]) + margin)
            if end > start:
                plan.append((index, start, end))
        if not plan:
            raise ValueError("Nenhum intervalo válido para exportar.")
        total_content = sum(end - start for _, start, end in plan)
        export_started = time.perf_counter()
        export_log(job_id, f"origem {media_path.name} ({info['width']}x{info['height']}), "
                           f"{len(plan)} lance(s), {fmt_time(total_content)} de vídeo")
        export_log(job_id, f"resolução da saída: {output_label}")
        section_files: dict[int, Path] = {}
        if remote_height:
            finish_job(job_id, message=f"Baixando os {len(plan)} lance(s) em {remote_height}p do YouTube…")
            download_started = time.perf_counter()
            section_files = download_sections(job_id, source["url"], plan, remote_height, work_dir,
                                              source.get("cookies", ""))
            export_log(job_id, f"download dos trechos: {time.perf_counter() - download_started:.1f}s")
        segment_paths: list[Path] = []
        done_content = 0.0
        with_outro = ADD_OUTRO and OUTRO_FILE.is_file()
        for number, (index, start, end) in enumerate(plan, 1):
            part = work_dir / f"part-{index:04d}.mp4"
            label = f"lance {number}/{len(plan)}"
            # Trecho já baixado: usa o arquivo inteiro. Caso contrário, corta do vídeo de origem.
            input_file = section_files[index] if remote_height else media_path
            input_args = (["-i", str(input_file)] if remote_height
                          else ["-ss", f"{start:.3f}", "-i", str(media_path), "-t", f"{end - start:.3f}"])
            # Último lance: escurece o fim (imagem e som) para o corte até o encerramento não ser brusco.
            video_filters = [scale_args[1]] if scale_args else []
            audio_args: list[str] = []
            if with_outro and number == len(plan):
                fade = min(OUTRO_FADE_SECONDS, end - start)
                fade_start = f"{end - start - fade:.3f}"
                video_filters.append(f"fade=t=out:st={fade_start}:d={fade:.3f}")
                if probe_streams(input_file)[1]:
                    audio_args = ["-af", f"afade=t=out:st={fade_start}:d={fade:.3f}"]
            video_args = ["-vf", ",".join(video_filters)] if video_filters else []
            elapsed = run_ffmpeg([
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *input_args,
                "-map", "0:v:0", "-map", "0:a?", *video_args, *audio_args,
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(part),
            ], job_id=job_id, content_seconds=end - start, base_done=done_content,
                total_content=total_content, label=label)
            segment_paths.append(part)
            done_content += end - start
            export_log(job_id, f"{label}: {fmt_time(end - start)} de vídeo em {elapsed:.1f}s "
                               f"({(end - start) / max(elapsed, 0.001):.1f}x)")
        if ADD_OUTRO:
            finish_job(job_id, message="Adicionando o encerramento…", progress=94)
            outro_part = make_outro_part(job_id, segment_paths[0], work_dir)
            if outro_part:
                segment_paths.append(outro_part)
        concat_started = time.perf_counter()
        list_file = work_dir / "concat.txt"
        list_file.write_text("".join(f"file '{path.name}'\n" for path in segment_paths), encoding="utf-8")
        stamp = time.strftime("%Y%m%d-%H%M")
        prefix = export_filename_prefix(source_name, media_path)
        output = EXPORT_DIR / f"{prefix}-{stamp}-{job_id[:8]}.mp4"
        finish_job(job_id, message="Juntando os lances…", progress=95)
        run([
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0",
            "-i", str(list_file), "-c", "copy", "-movflags", "+faststart", str(output),
        ], timeout=60 * 60)
        total_elapsed = time.perf_counter() - export_started
        export_log(job_id, f"junção: {time.perf_counter() - concat_started:.1f}s | total: {total_elapsed:.1f}s "
                           f"para {fmt_time(total_content)} de vídeo ({total_content / max(total_elapsed, 0.001):.1f}x)")
        finish_job(job_id, status="done", message="Vídeo final pronto.", progress=100,
                   download_url=f"/api/exports/{output.name}", name=output.name)
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or exc.stdout or "").strip()[-1200:]
        finish_job(job_id, status="error", message="O FFmpeg não conseguiu processar o vídeo.", detail=detail)
    except RuntimeError as exc:
        finish_job(job_id, status="error", detail=str(exc).strip()[-1200:],
                   message="Não consegui baixar os trechos em alta qualidade do YouTube. Tente exportar em 480p.")
    except Exception as exc:
        finish_job(job_id, status="error", message=str(exc))
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


@app.post("/api/export")
def export():
    data = request.json or {}
    media_id = data.get("media_id")
    with media_lock:
        path = active_media.get(media_id)
        orig_name = (media_names.get(media_id) or path.stem) if path else None
        source_info = dict(media_sources[media_id]) if media_id in media_sources else None
    if not path or not path.exists():
        return jsonify(error="Carregue um vídeo antes de exportar."), 400
    resolution = str(data.get("resolution", "original"))
    if resolution not in {"original", "480", "720", "1080"}:
        return jsonify(error="Resolução de saída inválida."), 400
    segments = data.get("segments", [])
    if not isinstance(segments, list) or not segments:
        return jsonify(error="Marque pelo menos um lance antes de exportar."), 400
    try:
        raw_margin = float(data.get("margin", 3))
        if not math.isfinite(raw_margin):
            raise ValueError("A margem de corte é inválida.")
        margin = min(15.0, max(0.0, raw_margin))
        info = probe(path)
        duration = info["duration"]
        normalized = []
        for item in segments:
            if not isinstance(item, dict):
                raise ValueError("Um dos intervalos marcados é inválido.")
            start, end = float(item["start"]), float(item["end"])
            if (not math.isfinite(start) or not math.isfinite(end)
                    or start < 0 or end <= start or start >= duration):
                raise ValueError("Um dos intervalos marcados é inválido.")
            normalized.append({"start": start, "end": min(end, duration)})
    except (KeyError, TypeError, ValueError) as exc:
        return jsonify(error=f"Intervalos inválidos: {exc}"), 400
    job_id = add_job("export")
    threading.Thread(
        target=export_worker,
        args=(job_id, path, normalized, margin, resolution, source_info, orig_name, info),
        daemon=True,
    ).start()
    return jsonify(job_id=job_id), 202


def normalize_analysis_periods(value: object, duration: float) -> list[dict[str, float]]:
    """Valida e junta períodos de análise sobrepostos.

    Uma lista vazia mantém o comportamento anterior: analisar o vídeo inteiro. Os períodos são
    normalizados no servidor para impedir trabalho duplicado e para nunca deixar o detector sair
    da faixa que a pessoa delimitou.
    """
    if value is None or value == []:
        return [{"start": 0.0, "end": duration}]
    if not isinstance(value, list):
        raise ValueError("Os períodos de análise precisam ser uma lista.")
    periods: list[tuple[float, float]] = []
    for item in value:
        if not isinstance(item, dict):
            raise ValueError("Um dos períodos de análise é inválido.")
        try:
            start, end = float(item["start"]), float(item["end"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("Um dos períodos de análise é inválido.") from exc
        if not math.isfinite(start) or not math.isfinite(end) or start < 0 or end <= start or start >= duration:
            raise ValueError("Um dos períodos de análise é inválido.")
        periods.append((start, min(end, duration)))
    periods.sort()
    merged: list[list[float]] = []
    for start, end in periods:
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [{"start": start, "end": end} for start, end in merged]


ALLOWED_SHIRTS = {"clara", "escura", "amarela", "vermelha", "azul", "verde"}


def normalize_shirt_colors(value: object) -> list[tuple[int, int, int]]:
    """Valida as amostras RGB opcionalmente clicadas na camisa dos jogadores."""
    if value is None or value == []:
        return []
    if not isinstance(value, list) or len(value) > 10:
        raise ValueError("As amostras de cor precisam ser uma lista com até 10 cliques.")
    colors: list[tuple[int, int, int]] = []
    for item in value:
        if not isinstance(item, (list, tuple)) or len(item) != 3:
            raise ValueError("Cada amostra de cor deve ter 3 valores RGB.")
        rgb = tuple(int(round(float(channel))) for channel in item)
        if any(channel < 0 or channel > 255 for channel in rgb):
            raise ValueError("Cada canal RGB precisa ficar entre 0 e 255.")
        colors.append(rgb)  # type: ignore[arg-type]
    return colors


def suggest_worker(job_id: str, media_path: Path, shirt: str,
                   periods: list[dict[str, float]],
                   shirt_colors: list[tuple[int, int, int]] | None = None) -> None:
    """Acha ataques e defesas somente nos períodos escolhidos e devolve intervalos sugeridos."""
    try:
        # Importado só aqui: o YOLO (onnxruntime) só é carregado quando a pessoa pede a sugestão.
        import detector

        info = probe(media_path)
        started = time.perf_counter()
        selected_duration = sum(period["end"] - period["start"] for period in periods)
        color_desc = (f"{len(shirt_colors)} clique(s) no vídeo" if shirt_colors else f"camisa {shirt}")
        export_log(job_id, f"analisando {media_path.name} ({len(periods)} período(s), "
                           f"{fmt_time(selected_duration)} de {fmt_time(info['duration'])}), {color_desc}", "sugestão")

        person_detector = detector.PersonDetector()
        period_samples: list[tuple[float, list[dict]]] = []
        completed_seconds = 0.0
        for number, period in enumerate(periods, 1):
            section_duration = period["end"] - period["start"]

            def progress(fraction: float, *, before: float = completed_seconds,
                         section: float = section_duration) -> None:
                total_fraction = (before + fraction * section) / max(selected_duration, 1.0)
                finish_job(job_id, message=f"Analisando período {number}/{len(periods)}… {total_fraction:.0%}",
                           progress=round(total_fraction * 100))

            samples = detector.extract_samples(
                media_path, info["duration"], info["width"], info["height"], start=period["start"],
                end=period["end"], progress=progress, detector=person_detector,
            )
            period_samples.append((period["end"], samples))
            completed_seconds += section_duration
            progress(1.0)

        sample_count = sum(len(samples) for _, samples in period_samples)
        if not sample_count:
            raise ValueError("Não consegui ler imagens desse vídeo para analisar.")
        mine_lab = [detector.rgb_to_lab(rgb) for rgb in shirt_colors] if shirt_colors else None
        diagnostics: dict = {}
        suggestions = detector.suggest_periods(
            period_samples, shirt=shirt, mine_colors=mine_lab, diagnostics_out=diagnostics
        )
        warnings = diagnostics.get("warnings", [])
        elapsed = time.perf_counter() - started
        export_log(
            job_id,
            f"{sample_count} quadros em {elapsed:.0f}s | {diagnostics.get('obs_count', 0)} obs. "
            f"({diagnostics.get('proto_mode', '?')}) | "
            f"{len(suggestions['ataque'])} ataque(s), {len(suggestions['defesa'])} defesa(s)",
            "sugestão",
        )
        for warning in warnings:
            export_log(job_id, f"aviso: {warning}", "sugestão")
        summary_msg = (
            f"Análise pronta: {len(suggestions['ataque'])} ataque(s) e "
            f"{len(suggestions['defesa'])} defesa(s) encontrados."
        )
        if warnings:
            summary_msg += " Aviso: " + " ".join(warnings)
        finish_job(
            job_id, status="done", progress=100, suggestions=suggestions,
            warnings=warnings, diagnostics=diagnostics, message=summary_msg,
        )
    except ImportError as exc:
        export_log(job_id, f"falta uma biblioteca: {exc}", "sugestão")
        finish_job(job_id, status="error", detail=str(exc),
                   message="A sugestão automática precisa do onnxruntime e do OpenCV. "
                           "Instale com: python -m pip install -r requirements.txt")
    except Exception as exc:
        export_log(job_id, f"erro: {exc}", "sugestão")
        finish_job(job_id, status="error", message=str(exc))


@app.post("/api/suggest")
def suggest_plays():
    data = request.json or {}
    with media_lock:
        path = active_media.get(data.get("media_id"))
    if not path or not path.exists():
        return jsonify(error="Carregue um vídeo antes de pedir a sugestão."), 400
    shirt = str(data.get("shirt", "clara")).lower()
    if shirt not in ALLOWED_SHIRTS:
        return jsonify(error="Informe a cor da camisa do seu time."), 400
    try:
        shirt_colors = normalize_shirt_colors(data.get("shirt_colors"))
        periods = normalize_analysis_periods(data.get("periods"), probe(path)["duration"])
    except (TypeError, ValueError) as exc:
        return jsonify(error=str(exc)), 400
    with jobs_lock:
        busy = any(job["kind"] == "suggest" and job["status"] == "processing" for job in jobs.values())
    if busy:  # duas análises ao mesmo tempo disputariam a CPU e as duas ficariam lentas
        return jsonify(error="Já existe uma análise em andamento. Espere ela terminar."), 409
    job_id = add_job("suggest")
    threading.Thread(
        target=suggest_worker, args=(job_id, path, shirt, periods, shirt_colors), daemon=True
    ).start()
    return jsonify(job_id=job_id), 202


@app.get("/api/markings/<video_key>")
def get_markings(video_key: str):
    if _markings_path(video_key) is None:
        return jsonify(error="Identificador de vídeo inválido."), 400
    return jsonify(load_markings(video_key))


@app.put("/api/markings/<video_key>")
def put_markings(video_key: str):
    try:
        result = save_markings(video_key, request.json or {})
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    except OSError as exc:
        return jsonify(error=f"Não consegui salvar as marcações: {exc}"), 500
    return jsonify(result)


@app.get("/api/exports")
def list_exports():
    return jsonify(exports=list_recent_exports())


def _resolve_export_file(filename: str) -> Path | None:
    safe_name = secure_filename(filename)
    if not safe_name or safe_name != filename or Path(safe_name).suffix.lower() != ".mp4":
        return None
    resolved_dir = EXPORT_DIR.resolve()
    candidate = (EXPORT_DIR / safe_name).resolve()
    if candidate.parent != resolved_dir:
        return None
    return candidate


@app.get("/api/exports/<filename>")
def exported(filename: str):
    path = _resolve_export_file(filename)
    if path is None or not path.is_file():
        return jsonify(error="Arquivo exportado não encontrado."), 404
    return send_file(path, as_attachment=True, download_name=path.name)


@app.delete("/api/exports/<filename>")
def delete_exported(filename: str):
    path = _resolve_export_file(filename)
    if path is None:
        return jsonify(error="Nome de arquivo inválido."), 400
    if is_busy_export_file(path.name):
        return jsonify(error="Este vídeo ainda está sendo processado na exportação."), 409
    if not path.is_file():
        return jsonify(error="Arquivo exportado não encontrado."), 404
    try:
        path.unlink()
    except OSError as exc:
        return jsonify(error=f"Não consegui apagar o arquivo: {exc}"), 500
    return jsonify(deleted=path.name, exports=list_recent_exports())


@app.errorhandler(413)
def too_large(_error):
    return jsonify(error="O arquivo excede o limite de 30 GB."), 413


if __name__ == "__main__":
    print("Editor de Lances disponível em http://127.0.0.1:5000")
    app.run(host="127.0.0.1", port=5000, threaded=True, debug=False)
