"""Cargar las claves desde la pantalla Cuentas, sin editar el .env a mano.

Paso a paso, cuando tocás "Guardar claves":
1. `clean` revisa lo que pegaste (espacios, comillas, o un valor puesto en el campo equivocado).
2. `write_env` cambia SOLO esas líneas del .env y deja todo lo demás como estaba. La primera vez
   guarda una copia del archivo anterior en .env.bak.
3. `save_credentials` actualiza la configuración en memoria, así no hace falta reiniciar la app.

Los secrets nunca vuelven a la pantalla: `credentials_view` solo dice si están cargados o no.
"""
from __future__ import annotations

import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

from app.config import ROOT, Settings


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    secret: bool = False
    optional: bool = False
    hint: str = ""


FIELDS: dict[str, list[Field]] = {
    "instagram": [
        Field("INSTAGRAM_APP_ID", "App ID", hint="Meta → App settings → Basic"),
        Field("INSTAGRAM_APP_SECRET", "App secret", secret=True, hint="Meta → App settings → Basic → Show"),
        Field("INSTAGRAM_CONFIG_ID", "Configuration ID", hint="Meta → Facebook Login for Business → Configurations"),
        Field("INSTAGRAM_REDIRECT_URI", "Página puente (https)",
              hint="La misma dirección que registraste en Meta, por ejemplo "
                   "https://TU-USUARIO.github.io/cb/instagram.html"),
        Field("INSTAGRAM_USER_ID", "ID de la cuenta de Instagram", optional=True,
              hint="Solo si al conectar la app te dice que no encontró tu cuenta"),
    ],
    "youtube": [
        Field("GOOGLE_CLIENT_ID", "Client ID", hint="Google Auth Platform → Clients"),
        Field("GOOGLE_CLIENT_SECRET", "Client secret", secret=True, hint="Google Auth Platform → Clients"),
    ],
    "tiktok": [
        Field("TIKTOK_CLIENT_KEY", "Client key", hint="TikTok → tu app → Sandbox → Credentials"),
        Field("TIKTOK_CLIENT_SECRET", "Client secret", secret=True, hint="TikTok → tu app → Sandbox → Credentials"),
    ],
}


class CredentialError(ValueError):
    """El valor pegado no sirve; el mensaje se muestra tal cual en la pantalla."""


def credentials_view(settings: Settings, platform: str) -> list[dict]:
    """Lo que necesita el formulario. De los secrets solo sale si están cargados, nunca el valor."""
    out = []
    for f in FIELDS[platform]:
        value = getattr(settings, f.key.lower())
        out.append({"key": f.key, "label": f.label, "secret": f.secret, "optional": f.optional,
                    "hint": f.hint, "set": bool(value), "value": "" if f.secret else value})
    return out


def clean(field: Field, raw: str) -> str:
    value = raw.strip()
    if value.startswith(f"{field.key}="):  # pegaron la línea entera del .env
        value = value.split("=", 1)[1].strip()
    if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1].strip()
    if not value:
        if field.optional:
            return ""
        raise CredentialError(f"{field.label}: no puede quedar vacío.")
    if not re.fullmatch(r"[\x21-\x7e]+", value) or re.search(r"[\"'`#\\]|\$\{", value):
        raise CredentialError(f"{field.label}: tiene espacios o caracteres raros. Copialo de nuevo con el "
                              "botón de copiar de la consola.")
    if field.key in ("INSTAGRAM_APP_ID", "INSTAGRAM_CONFIG_ID", "INSTAGRAM_USER_ID") and not value.isdigit():
        raise CredentialError(f"{field.label}: tiene que ser solo números. ¿No pegaste otro dato?")
    if field.key == "GOOGLE_CLIENT_ID" and not value.endswith(".apps.googleusercontent.com"):
        raise CredentialError("Client ID: el de Google termina en .apps.googleusercontent.com. ¿No pegaste el secret?")
    if field.key == "INSTAGRAM_REDIRECT_URI" and not re.match(r"https://[^/]+/.", value):
        raise CredentialError("Página puente: tiene que empezar con https:// e incluir la página, por ejemplo "
                              "https://TU-USUARIO.github.io/cb/instagram.html")
    return value


def write_env(path: Path, values: dict[str, str]) -> None:
    """Cambia esas claves en el .env y conserva el resto (comentarios, orden y fines de línea)."""
    exists = path.exists()
    source = path if exists else ROOT / ".env.example"
    raw = source.read_bytes() if source.exists() else b""
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise CredentialError("El archivo .env no está guardado en UTF-8. Abrilo con el Bloc de notas y usá "
                              "Guardar como → Codificación: UTF-8.") from exc
    newline = "\r\n" if "\r\n" in text or (not text and os.name == "nt") else "\n"
    lines = text.splitlines(keepends=True)
    for key, value in values.items():
        pattern = re.compile(rf"\s*(?:export\s+)?{re.escape(key)}\s*=")
        found = [i for i, line in enumerate(lines) if pattern.match(line)]
        for i in found:  # si está repetida, todas quedan iguales
            lines[i] = f"{key}={value}{newline}"
        if not found:
            if lines and not lines[-1].endswith(("\n", "\r")):
                lines[-1] += newline
            lines.append(f"{key}={value}{newline}")
    backup = path.with_name(path.name + ".bak")
    if exists and not backup.exists():
        shutil.copy2(path, backup)
    # se escribe aparte y se reemplaza de una: si algo falla en el medio, el .env anterior queda entero
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".env.")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write("".join(lines).encode("utf-8"))
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def save_credentials(settings: Settings, platform: str, raw: dict[str, str]) -> list[str]:
    """Guarda los campos que vinieron y devuelve los que cambiaron. Si nada cambió, no toca el .env."""
    fields = {f.key: f for f in FIELDS[platform]}
    unknown = set(raw) - set(fields)
    if unknown:
        raise CredentialError(f"Clave desconocida: {', '.join(sorted(unknown))}")
    values = {k: clean(fields[k], v) for k, v in raw.items()}
    changed = {k: v for k, v in values.items() if getattr(settings, k.lower()) != v}
    if changed:
        write_env(settings.env_file, changed)
        for k, v in changed.items():
            setattr(settings, k.lower(), v)
    return list(changed)
