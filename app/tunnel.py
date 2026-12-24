"""Túnel temporal para que Instagram pueda descargar el video.

Paso a paso (qué es cada pieza):
- **Mini servidor de un solo archivo:** un servidor HTTP chiquito, en un puerto aleatorio de tu PC
  (nunca el 8000 de la app), que sirve UN archivo en la ruta `/m/<token>.mp4`. El token es aleatorio y
  largo, así que nadie puede adivinar la dirección. Cualquier otra ruta, o un token incorrecto, da 404.
- **cloudflared:** el programa de Cloudflare que crea un "túnel rápido": una dirección pública
  `https://<algo>.trycloudflare.com` que reenvía a ese mini servidor. Es gratis y no pide cuenta.
- **Cierre:** al salir del bloque `async with`, o a los 15 minutos como máximo, se apaga cloudflared,
  se apaga el mini servidor y el token deja de valer.
- **Esperar al DNS:** la dirección nueva tarda en existir. Antes de usarla le preguntamos a DNS públicos
  por HTTPS (Cloudflare y Google), no al DNS de Windows: si a Windows le preguntás muy temprano, se guarda
  "no existe" por un rato y falla aunque el túnel ya ande. Si la dirección no aparece en un minuto, se
  cierra ese túnel y se abre otro nuevo.
- **Plan C, serveo:** si Cloudflare no levanta, se usa serveo.net: otro túnel gratis y sin cuenta que
  se abre con `ssh` (viene con Windows). Es más lento, así que a los clips pesados se les hace antes una
  copia más liviana (Instagram igual recomprime todo lo que subís).
"""
from __future__ import annotations

import asyncio
import logging
import re
import secrets
import subprocess
import threading
import time
from contextlib import asynccontextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import AsyncIterator, Awaitable, Callable
from urllib.parse import urlsplit

import httpx

from app.platforms.base import PlatformError

log = logging.getLogger(__name__)

MAX_LIFETIME_SECONDS = 15 * 60
URL_RE = re.compile(r"https://(?!api\.)[a-z0-9-]+\.trycloudflare\.com", re.IGNORECASE)
CHUNK = 256 * 1024
TUNNEL_ATTEMPTS = 2       # túneles de Cloudflare que se prueban antes de pasar a serveo
DNS_TIMEOUT = 60          # segundos que esperamos a que la dirección exista en el DNS público
REACH_TIMEOUT = 45        # segundos que esperamos a que el túnel responda 200
SERVEO_URL_RE = re.compile(r"https://[a-z0-9.-]+\.(?:serveousercontent\.com|serveo\.net)", re.IGNORECASE)
LIGHT_MIN_BYTES = 50 * 1024 * 1024  # por serveo, los clips más pesados que esto van en copia liviana
DOH_RESOLVERS = ("https://cloudflare-dns.com/dns-query", "https://dns.google/resolve")


class TunnelError(PlatformError):
    """Falla del túnel. Casi siempre es pasajera (Cloudflare), así que por defecto se reintenta sola."""

    def __init__(self, message: str, retriable: bool = True):
        super().__init__("Instagram (túnel): " + message, retriable=retriable)


class OneFileServer:
    """Servidor HTTP local que expone un único archivo bajo un token aleatorio."""

    def __init__(self, file_path: Path, host: str = "127.0.0.1", port: int = 0):
        self.file_path = Path(file_path)
        self.token: str | None = secrets.token_urlsafe(32)
        self.suffix = self.file_path.suffix.lower() or ".mp4"
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):  # silencioso
                log.debug("tunnel-server: " + fmt, *args)

            def _not_found(self):
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def _serve(self, with_body: bool):
                if server.token is None or self.path.split("?", 1)[0] != server.path:
                    return self._not_found()
                size = server.file_path.stat().st_size
                start, end = 0, size - 1
                rng = self.headers.get("Range")
                status = 200
                if rng:
                    m = re.match(r"bytes=(\d*)-(\d*)$", rng.strip())
                    if m and (m.group(1) or m.group(2)):
                        if m.group(1):
                            start = int(m.group(1))
                            end = int(m.group(2)) if m.group(2) else size - 1
                        else:
                            start = max(0, size - int(m.group(2)))
                        end = min(end, size - 1)
                        if start > end:
                            self.send_response(416)
                            self.send_header("Content-Range", f"bytes */{size}")
                            self.send_header("Content-Length", "0")
                            self.end_headers()
                            return
                        status = 206
                length = end - start + 1
                self.send_response(status)
                ctype = "video/quicktime" if server.suffix == ".mov" else "video/mp4"
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(length))
                self.send_header("Accept-Ranges", "bytes")
                if status == 206:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                self.end_headers()
                if not with_body:
                    return
                with open(server.file_path, "rb") as fh:
                    fh.seek(start)
                    remaining = length
                    while remaining > 0:
                        data = fh.read(min(CHUNK, remaining))
                        if not data:
                            break
                        try:
                            self.wfile.write(data)
                        except (BrokenPipeError, ConnectionResetError):
                            return
                        remaining -= len(data)

            def do_GET(self):
                self._serve(True)

            def do_HEAD(self):
                self._serve(False)

            def _reject(self):
                self._not_found()

            do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _reject

        self.httpd = ThreadingHTTPServer((host, port), Handler)
        self.httpd.daemon_threads = True
        self._thread: threading.Thread | None = None

    @property
    def path(self) -> str:
        return f"/m/{self.token}{self.suffix}"

    @property
    def port(self) -> int:
        return self.httpd.server_address[1]

    @property
    def local_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self) -> None:
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self.token = None  # el token deja de valer aunque quede algún pedido en vuelo
        try:
            self.httpd.shutdown()
            self.httpd.server_close()
        except Exception:  # pragma: no cover
            pass


class CloudflaredProcess:
    """Arranca `cloudflared tunnel --url ...` y lee de su salida la dirección pública."""

    def __init__(self, binary: str, local_url: str):
        self.binary = binary
        self.local_url = local_url
        self.proc: subprocess.Popen | None = None
        self.public_url: str | None = None
        self._found = threading.Event()
        self._lines: list[str] = []

    def start(self, timeout: float = 90) -> str:
        flags = 0
        if hasattr(subprocess, "CREATE_NO_WINDOW"):
            flags = subprocess.CREATE_NO_WINDOW  # Windows: sin ventana de consola
        try:
            self.proc = subprocess.Popen(
                [self.binary, "tunnel", "--no-autoupdate", "--protocol", "http2", "--url", self.local_url],
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                text=True, encoding="utf-8", errors="replace", creationflags=flags,
            )
        except FileNotFoundError as exc:
            raise TunnelError(
                "No encontré cloudflared. Ejecutá instalar.bat o poné la ruta en CLOUDFLARED_PATH del .env.",
                retriable=False,
            ) from exc
        threading.Thread(target=self._read, daemon=True).start()
        deadline = time.monotonic() + timeout
        while not self._found.wait(0.5):
            if self.proc.poll() is not None or time.monotonic() >= deadline:
                break
        if not self._found.is_set():
            time.sleep(0.3)  # dejar que el lector junte las últimas líneas
            self.stop()
            raise TunnelError(f"cloudflared no devolvió una dirección pública en {int(timeout)} s. {self.diagnostic()}")
        assert self.public_url
        return self.public_url

    def _read(self) -> None:
        assert self.proc and self.proc.stderr
        for line in self.proc.stderr:  # se sigue leyendo para que el proceso no se trabe
            self._lines.append(line.strip())
            del self._lines[:-50]
            if not self._found.is_set():
                m = URL_RE.search(line)
                if m:
                    self.public_url = m.group(0)
                    self._found.set()

    def diagnostic(self) -> str:
        """Las líneas útiles de la salida de cloudflared (errores), sin el texto legal del principio."""
        errors = [ln for ln in self._lines if " ERR " in f" {ln} " or "error" in ln.lower()]
        if self.proc and self.proc.poll() is not None:
            errors.append(f"(cloudflared se cerró con código {self.proc.returncode})")
        if not errors:
            errors = [ln for ln in self._lines[-3:] if "Thank you for trying" not in ln]
        text = " | ".join(errors[-4:])
        return f"Detalle: {text[:400]}" if text else "cloudflared no mostró ningún error."

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:  # pragma: no cover
                self.proc.kill()


class Tunnel:
    """Une el mini servidor y cloudflared. Se usa con `open_tunnel(...)`."""

    def __init__(self, file_path: Path, cloudflared: str = "cloudflared",
                 max_lifetime: float = MAX_LIFETIME_SECONDS):
        self.server = OneFileServer(file_path)
        self.cloudflared = CloudflaredProcess(cloudflared, self.server.local_url)
        self.max_lifetime = max_lifetime
        self.public_url: str | None = None
        self.closed = False
        self._timer: threading.Timer | None = None

    def open(self) -> str:
        self.server.start()
        try:
            base = self.cloudflared.start()
        except Exception:
            self.server.stop()
            raise
        self.public_url = base + self.server.path
        self._timer = threading.Timer(self.max_lifetime, self.close)
        self._timer.daemon = True
        self._timer.start()
        return self.public_url

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        if self._timer:
            self._timer.cancel()
        self.cloudflared.stop()
        self.server.stop()


class SshTunnel:
    """Plan C: túnel de serveo.net por SSH. Misma forma de uso que `Tunnel`."""

    def __init__(self, file_path: Path, ssh: str = "ssh", host: str = "serveo.net",
                 max_lifetime: float = MAX_LIFETIME_SECONDS):
        self.server = OneFileServer(file_path)
        self.ssh = ssh
        self.host = host
        self.max_lifetime = max_lifetime
        self.proc: subprocess.Popen | None = None
        self.public_url: str | None = None
        self.closed = False
        self._found = threading.Event()
        self._base: str | None = None
        self._lines: list[str] = []
        self._timer: threading.Timer | None = None

    def open(self, timeout: float = 40) -> str:
        self.server.start()
        flags = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0
        try:
            self.proc = subprocess.Popen(
                [self.ssh, "-o", "StrictHostKeyChecking=accept-new", "-o", "ServerAliveInterval=30",
                 "-o", "ExitOnForwardFailure=yes", "-R", f"80:127.0.0.1:{self.server.port}", self.host],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                text=True, encoding="utf-8", errors="replace", creationflags=flags)
        except FileNotFoundError as exc:
            self.server.stop()
            raise TunnelError("No encontré ssh para el túnel de serveo.", retriable=False) from exc
        threading.Thread(target=self._read, daemon=True).start()
        deadline = time.monotonic() + timeout
        while not self._found.wait(0.5):
            if self.proc.poll() is not None or time.monotonic() >= deadline:
                break
        if not self._found.is_set():
            detail = " | ".join(ln for ln in self._lines[-3:] if ln)[:300]
            self.close()
            raise TunnelError(f"serveo no devolvió una dirección pública. {detail}".strip())
        assert self._base
        self.public_url = self._base + self.server.path
        self._timer = threading.Timer(self.max_lifetime, self.close)
        self._timer.daemon = True
        self._timer.start()
        return self.public_url

    def _read(self) -> None:
        assert self.proc and self.proc.stdout
        for line in self.proc.stdout:
            self._lines.append(line.strip())
            del self._lines[:-20]
            if not self._found.is_set():
                m = SERVEO_URL_RE.search(line)
                if m:
                    self._base = m.group(0)
                    self._found.set()

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        if self._timer:
            self._timer.cancel()
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:  # pragma: no cover
                self.proc.kill()
        self.server.stop()


def make_light_copy(src: Path, ffmpeg: str = "ffmpeg") -> Path:
    """Copia más liviana del clip (misma resolución, ~3,5 Mbps) para túneles lentos."""
    dest = Path(src).with_name(Path(src).stem + "_liviano.mp4")
    if dest.exists() and dest.stat().st_size > 0:
        return dest
    flags = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0
    cmd = [ffmpeg, "-v", "error", "-y", "-i", str(src), "-map", "0:v:0", "-map", "0:a:0?",
           "-c:v", "libx264", "-preset", "medium", "-b:v", "3500k", "-maxrate", "4500k", "-bufsize", "7000k",
           "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(dest)]
    try:
        subprocess.run(cmd, check=True, capture_output=True, timeout=20 * 60, creationflags=flags)
    except (OSError, subprocess.SubprocessError) as exc:
        dest.unlink(missing_ok=True)
        raise TunnelError(f"No pude hacer la copia liviana del video ({exc.__class__.__name__}).") from exc
    return dest


async def resolves_publicly(host: str, client: httpx.AsyncClient) -> bool:
    """¿Algún DNS público (consultado por HTTPS) ya conoce esta dirección?"""
    for resolver in DOH_RESOLVERS:
        try:
            r = await client.get(resolver, params={"name": host, "type": "A"},
                                 headers={"accept": "application/dns-json"})
            data = r.json()
        except (httpx.HTTPError, ValueError):
            continue
        if data.get("Status") == 0 and any(a.get("type") == 1 for a in data.get("Answer") or []):
            return True
    return False


Resolver = Callable[[str, httpx.AsyncClient], Awaitable[bool]]


async def wait_until_resolvable(host: str, timeout: float = DNS_TIMEOUT, interval: float = 3,
                                resolver: Resolver = resolves_publicly) -> bool:
    deadline = time.monotonic() + timeout
    async with httpx.AsyncClient(timeout=10) as client:
        while True:
            if await resolver(host, client):
                return True
            if time.monotonic() >= deadline:
                return False
            await asyncio.sleep(interval)


def _is_dns_error(exc: Exception) -> bool:
    text = str(exc).lower()
    return "getaddrinfo" in text or "name or service not known" in text or "nodename nor servname" in text


async def wait_until_reachable(url: str, timeout: float = REACH_TIMEOUT, interval: float = 2) -> None:
    """Los túneles rápidos tardan unos segundos en responder: esperamos a que la URL dé 200.

    Si el DNS público ya confirmó la dirección y lo único que falla es el DNS de esta PC (que todavía no
    la ve), seguimos igual: Instagram la descarga desde sus servidores, no desde tu PC."""
    deadline = time.monotonic() + timeout
    last = ""
    only_dns_errors = True
    async with httpx.AsyncClient(timeout=10) as client:
        while time.monotonic() < deadline:
            try:
                r = await client.head(url)
                if r.status_code == 200:
                    return
                last = f"HTTP {r.status_code}"
                only_dns_errors = False
            except httpx.HTTPError as exc:
                last = str(exc) or exc.__class__.__name__
                only_dns_errors = only_dns_errors and _is_dns_error(exc)
            await asyncio.sleep(interval)
    if only_dns_errors and last:
        log.warning("túnel: esta PC todavía no resuelve %s, pero el DNS público sí; sigo", url.split("/m/")[0])
        return
    raise TunnelError(f"El túnel no respondió a tiempo ({last}).")


Progress = Callable[[str], Awaitable[None]]


async def _no_progress(_msg: str) -> None:
    return None


async def _open_checked(tunnel, dns_timeout: float, resolver: Resolver,
                        reach: Callable[[str], Awaitable[None]]) -> str:
    """Abre el túnel y espera a que su dirección exista y responda. Si falla, lo cierra."""
    try:
        url = await asyncio.to_thread(tunnel.open)
        host = urlsplit(url).hostname or ""
        if not await wait_until_resolvable(host, dns_timeout, resolver=resolver):
            raise TunnelError(f"la dirección {host} no apareció en el DNS en {int(dns_timeout)} s")
        await reach(url)
        return url
    except BaseException:
        await asyncio.to_thread(tunnel.close)
        raise


@asynccontextmanager
async def open_tunnel(file_path: Path, cloudflared: str = "cloudflared", *,
                      attempts: int = TUNNEL_ATTEMPTS, dns_timeout: float = DNS_TIMEOUT,
                      make_tunnel: Callable[[Path, str], Tunnel] = Tunnel,
                      resolver: Resolver = resolves_publicly,
                      reach: Callable[[str], Awaitable[None]] = wait_until_reachable,
                      fallback: bool = True, ssh: str = "ssh", ffmpeg: str = "ffmpeg",
                      make_fallback: Callable[[Path, str], SshTunnel] = SshTunnel,
                      light_copy: Callable[[Path, str], Path] = make_light_copy,
                      progress: Progress | None = None) -> AsyncIterator[str]:
    """Abre un túnel que funcione de verdad: Cloudflare (probando túneles nuevos) y, si no, serveo."""
    progress = progress or _no_progress
    errors: list[str] = []
    tunnel = url = None
    extra_file: Path | None = None
    for attempt in range(1, attempts + 1):
        await progress(f"Abriendo el túnel de Cloudflare (intento {attempt} de {attempts})…")
        candidate = make_tunnel(file_path, cloudflared)
        try:
            url = await _open_checked(candidate, dns_timeout, resolver, reach)
            tunnel = candidate
            break
        except TunnelError as exc:
            if not exc.retriable and not fallback:
                raise
            errors.append("Cloudflare: " + exc.message.removeprefix("Instagram (túnel): "))
            log.warning("túnel: intento %s de %s falló: %s", attempt, attempts, errors[-1])
            if not exc.retriable:
                break  # cloudflared no está instalado: no tiene sentido insistir
    if tunnel is None and fallback:
        serve = Path(file_path)
        try:
            if serve.stat().st_size > LIGHT_MIN_BYTES:
                await progress("Cloudflare no anda. Preparando una copia más liviana del video para serveo…")
                serve = extra_file = await asyncio.to_thread(light_copy, Path(file_path), ffmpeg)
            await progress("Abriendo el túnel alternativo (serveo)…")
            candidate = make_fallback(serve, ssh)
            url = await _open_checked(candidate, dns_timeout, resolver, reach)
            tunnel = candidate
        except TunnelError as exc:
            errors.append("serveo: " + exc.message.removeprefix("Instagram (túnel): "))
            log.warning("túnel: serveo falló: %s", errors[-1])
    if tunnel is None or url is None:
        if extra_file:
            extra_file.unlink(missing_ok=True)
        raise TunnelError("Ningún túnel funcionó. " + " / ".join(errors))
    try:
        yield url
    finally:
        await asyncio.to_thread(tunnel.close)
        if extra_file:
            extra_file.unlink(missing_ok=True)


TunnelFactory = Callable[..., "AsyncIterator[str]"]
