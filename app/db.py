"""Base de datos SQLite: cuentas, publicaciones (posts), trabajos por red (jobs) y ajustes."""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    platform TEXT PRIMARY KEY,
    access_token TEXT,
    refresh_token TEXT,
    expires_at TEXT,
    refresh_expires_at TEXT,
    account_id TEXT,
    account_name TEXT,
    status TEXT NOT NULL DEFAULT 'conectada',
    extra TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    filename TEXT NOT NULL,
    path TEXT NOT NULL,
    base_text TEXT NOT NULL DEFAULT '',
    scheduled_at TEXT,
    validation TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id INTEGER NOT NULL REFERENCES posts(id),
    platform TEXT NOT NULL,
    status TEXT NOT NULL,
    text TEXT NOT NULL DEFAULT '',
    title TEXT,
    privacy TEXT,
    scheduled_at TEXT,
    late INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    note TEXT,
    thumbnail TEXT,
    url TEXT,
    external_id TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    started_at TEXT,
    finished_at TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS templates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    text TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS inbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT NOT NULL,
    filename TEXT NOT NULL,
    size INTEGER NOT NULL,
    mtime REAL NOT NULL,
    detected_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'nuevo',
    post_id INTEGER,
    UNIQUE(path, size, mtime)
);
CREATE TABLE IF NOT EXISTS oauth_states (
    state TEXT PRIMARY KEY,
    platform TEXT NOT NULL,
    verifier TEXT,
    created_at TEXT NOT NULL
);
"""

DEFAULT_SETTINGS: dict[str, Any] = {
    "tiktok_mode": "borrador",  # borrador | manual | directo
    "youtube_shorts_tag": True,
    "delete_uploads_when_done": False,
    "tiktok_metrics": False,  # pedir el permiso video.list para ver métricas de TikTok
    "watch_enabled": True,
    "watch_folder": "",  # vacío = la de WATCH_FOLDER en .env (o la carpeta por defecto)
}

# Columnas que se agregaron después de la v1 (se crean solas en bases viejas)
MIGRATIONS = {
    "jobs": {
        "thumbnail": "TEXT",          # miniatura elegida para YouTube
        "metrics": "TEXT",            # JSON: {"views", "likes", "comments", "shares", "error", "note"}
        "metrics_at": "TEXT",         # cuándo se actualizaron por última vez
        "metrics_id": "TEXT",         # id del video en la red para pedir métricas (si difiere de external_id)
        "auto_retries": "INTEGER NOT NULL DEFAULT 0",  # reintentos automáticos ya usados (túnel caído, etc.)
    },
}

# Estados de un clip de la carpeta vigilada
INBOX_NUEVO = "nuevo"
INBOX_USADO = "usado"
INBOX_DESCARTADO = "descartado"

# Estados de un trabajo
PENDIENTE = "pendiente"
PROGRAMADO = "programado"
SUBIENDO = "subiendo"
PROCESANDO = "procesando"
REINTENTANDO = "reintentando"  # falló por algo pasajero: vuelve a probar solo a la hora de scheduled_at
PUBLICADO = "publicado"
BORRADOR_ENVIADO = "borrador_enviado"
LISTO_PARA_SUBIR = "listo_para_subir"
ERROR = "error"
CANCELADO = "cancelado"

FINAL_STATES = {PUBLICADO, BORRADOR_ENVIADO, LISTO_PARA_SUBIR, ERROR, CANCELADO}
RUNNABLE_STATES = {PENDIENTE, PROGRAMADO, REINTENTANDO, ERROR}


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


class Database:
    def __init__(self, path: Path | str):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._migrate()
            self._conn.commit()

    def _migrate(self) -> None:
        for table, cols in MIGRATIONS.items():
            have = {r[1] for r in self._conn.execute(f"PRAGMA table_info({table})").fetchall()}
            for col, decl in cols.items():
                if col not in have:
                    self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")

    # --- helpers ---
    def execute(self, sql: str, params: tuple | dict = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self._conn.execute(sql, params)
            self._conn.commit()
            return cur

    def one(self, sql: str, params: tuple | dict = ()) -> dict | None:
        with self._lock:
            row = self._conn.execute(sql, params).fetchone()
            return dict(row) if row else None

    def all(self, sql: str, params: tuple | dict = ()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._conn.execute(sql, params).fetchall()]

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # --- settings ---
    def get_settings(self) -> dict[str, Any]:
        out = dict(DEFAULT_SETTINGS)
        for row in self.all("SELECT key, value FROM settings"):
            out[row["key"]] = json.loads(row["value"])
        return out

    def set_setting(self, key: str, value: Any) -> None:
        self.execute(
            "INSERT INTO settings(key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, json.dumps(value)),
        )

    # --- accounts ---
    def get_account(self, platform: str) -> dict | None:
        acc = self.one("SELECT * FROM accounts WHERE platform = ?", (platform,))
        if acc:
            acc["extra"] = json.loads(acc["extra"] or "{}")
        return acc

    def save_account(self, platform: str, **fields: Any) -> None:
        current = self.get_account(platform) or {"platform": platform, "extra": {}}
        if "extra" in fields:
            merged = dict(current.get("extra") or {})
            merged.update(fields.pop("extra") or {})
            fields["extra"] = merged
        current.update(fields)
        current["updated_at"] = iso(now_utc())
        cols = [
            "platform", "access_token", "refresh_token", "expires_at", "refresh_expires_at",
            "account_id", "account_name", "status", "extra", "updated_at",
        ]
        values = [current.get(c) for c in cols]
        values[cols.index("extra")] = json.dumps(current.get("extra") or {})
        values[cols.index("status")] = current.get("status") or "conectada"
        self.execute(
            f"INSERT OR REPLACE INTO accounts({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
            tuple(values),
        )

    def delete_account(self, platform: str) -> None:
        self.execute("DELETE FROM accounts WHERE platform = ?", (platform,))

    # --- oauth state ---
    def save_oauth_state(self, state: str, platform: str, verifier: str | None) -> None:
        self.execute(
            "INSERT INTO oauth_states(state, platform, verifier, created_at) VALUES (?, ?, ?, ?)",
            (state, platform, verifier, iso(now_utc())),
        )

    def pop_oauth_state(self, state: str, platform: str) -> dict | None:
        row = self.one("SELECT * FROM oauth_states WHERE state = ? AND platform = ?", (state, platform))
        if row:
            self.execute("DELETE FROM oauth_states WHERE state = ?", (state,))
        return row

    # --- carpeta vigilada (inbox) ---
    def inbox_known(self, path: str, size: int, mtime: float) -> bool:
        return self.one("SELECT 1 FROM inbox WHERE path = ? AND size = ? AND mtime = ?",
                        (path, size, mtime)) is not None

    def add_inbox(self, path: str, filename: str, size: int, mtime: float) -> int | None:
        """Anota un clip nuevo. Si ya hay una publicación con ese nombre de archivo, lo marca como usado
        (así los clips viejos que ya subiste no aparecen como nuevos). Si el archivo ya estaba anotado y cambió,
        es una versión nueva: reemplaza a la anterior en la lista. Devuelve el id si quedó 'nuevo'."""
        already = self.one("SELECT id FROM posts WHERE filename = ? ORDER BY id DESC LIMIT 1", (filename,))
        seen = self.one("SELECT 1 FROM inbox WHERE path = ?", (path,))
        status = INBOX_USADO if already and not seen else INBOX_NUEVO
        self.execute("DELETE FROM inbox WHERE path = ? AND status = ?", (path, INBOX_NUEVO))
        cur = self.execute(
            "INSERT OR IGNORE INTO inbox(path, filename, size, mtime, detected_at, status, post_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (path, filename, size, mtime, iso(now_utc()), status, already["id"] if already else None),
        )
        return int(cur.lastrowid) if cur.rowcount == 1 and status == INBOX_NUEVO else None

    def get_inbox(self, item_id: int) -> dict | None:
        return self.one("SELECT * FROM inbox WHERE id = ?", (item_id,))

    def list_inbox(self, status: str = INBOX_NUEVO) -> list[dict]:
        return self.all("SELECT * FROM inbox WHERE status = ? ORDER BY mtime DESC, id DESC", (status,))

    def set_inbox_status(self, item_id: int, status: str, post_id: int | None = None) -> None:
        self.execute("UPDATE inbox SET status = ?, post_id = COALESCE(?, post_id) WHERE id = ?",
                     (status, post_id, item_id))

    def forget_missing_inbox(self) -> None:
        """Saca de la lista los clips nuevos cuyo archivo ya no está (lo borraste o lo moviste)."""
        for row in self.list_inbox():
            if not Path(row["path"]).exists():
                self.execute("DELETE FROM inbox WHERE id = ?", (row["id"],))

    # --- posts & jobs ---
    def create_post(self, filename: str, path: str, base_text: str,
                    scheduled_at: str | None, validation: dict) -> int:
        cur = self.execute(
            "INSERT INTO posts(created_at, filename, path, base_text, scheduled_at, validation) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (iso(now_utc()), filename, path, base_text, scheduled_at, json.dumps(validation)),
        )
        return int(cur.lastrowid)

    def get_post(self, post_id: int) -> dict | None:
        post = self.one("SELECT * FROM posts WHERE id = ?", (post_id,))
        if post:
            post["validation"] = json.loads(post["validation"] or "{}")
        return post

    def list_posts(self) -> list[dict]:
        posts = self.all("SELECT * FROM posts ORDER BY created_at DESC, id DESC")
        for p in posts:
            p["validation"] = json.loads(p["validation"] or "{}")
        return posts

    def create_job(self, post_id: int, platform: str, status: str, text: str,
                   title: str | None = None, privacy: str | None = None,
                   scheduled_at: str | None = None, thumbnail: str | None = None) -> int:
        cur = self.execute(
            "INSERT INTO jobs(post_id, platform, status, text, title, privacy, scheduled_at, thumbnail, "
            "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (post_id, platform, status, text, title, privacy, scheduled_at, thumbnail, iso(now_utc())),
        )
        return int(cur.lastrowid)

    @staticmethod
    def _job_row(job: dict | None) -> dict | None:
        if job is not None:
            job["metrics"] = json.loads(job.get("metrics") or "null")
        return job

    def get_job(self, job_id: int) -> dict | None:
        return self._job_row(self.one("SELECT * FROM jobs WHERE id = ?", (job_id,)))

    def jobs_for_post(self, post_id: int) -> list[dict]:
        rows = self.all("SELECT * FROM jobs WHERE post_id = ? ORDER BY id", (post_id,))
        return [self._job_row(r) for r in rows]

    def update_job(self, job_id: int, **fields: Any) -> None:
        fields["updated_at"] = iso(now_utc())
        if "metrics" in fields and not isinstance(fields["metrics"], (str, type(None))):
            fields["metrics"] = json.dumps(fields["metrics"])
        sets = ", ".join(f"{k} = ?" for k in fields)
        self.execute(f"UPDATE jobs SET {sets} WHERE id = ?", (*fields.values(), job_id))

    def claim_job(self, job_id: int, allowed: set[str] = RUNNABLE_STATES) -> bool:
        """Marca un trabajo como 'subiendo' solo si nadie lo tomó antes (evita ejecutarlo dos veces)."""
        placeholders = ", ".join("?" * len(allowed))
        cur = self.execute(
            f"UPDATE jobs SET status = ?, error = NULL, started_at = ?, attempts = attempts + 1, "
            f"updated_at = ? WHERE id = ? AND status IN ({placeholders})",
            (SUBIENDO, iso(now_utc()), iso(now_utc()), job_id, *sorted(allowed)),
        )
        return cur.rowcount == 1

    def due_jobs(self, now: datetime) -> list[dict]:
        rows = self.all("SELECT * FROM jobs WHERE status IN (?, ?)", (PROGRAMADO, REINTENTANDO))
        return [r for r in rows if (parse_iso(r["scheduled_at"]) or now) <= now]

    def unlinked_tiktok_jobs(self) -> list[dict]:
        rows = self.all("SELECT * FROM jobs WHERE platform = 'tiktok' AND status IN (?, ?) "
                        "AND (metrics_id IS NULL OR metrics_id = '') ORDER BY finished_at",
                        (BORRADOR_ENVIADO, LISTO_PARA_SUBIR))
        return [self._job_row(r) for r in rows]

    def linked_tiktok_ids(self) -> set[str]:
        rows = self.all("SELECT metrics_id FROM jobs WHERE platform = 'tiktok' AND metrics_id IS NOT NULL "
                        "AND metrics_id != ''")
        return {r["metrics_id"] for r in rows}

    def interrupted_jobs(self) -> list[dict]:
        return self.all("SELECT * FROM jobs WHERE status IN (?, ?)", (SUBIENDO, PROCESANDO))

    # --- plantillas de texto (hashtags, firmas, etc.) ---
    def list_templates(self) -> list[dict]:
        return self.all("SELECT * FROM templates ORDER BY name COLLATE NOCASE, id")

    def get_template(self, template_id: int) -> dict | None:
        return self.one("SELECT * FROM templates WHERE id = ?", (template_id,))

    def create_template(self, name: str, text: str) -> int:
        now = iso(now_utc())
        cur = self.execute(
            "INSERT INTO templates(name, text, created_at, updated_at) VALUES (?, ?, ?, ?)",
            (name, text, now, now),
        )
        return int(cur.lastrowid)

    def update_template(self, template_id: int, name: str, text: str) -> None:
        self.execute(
            "UPDATE templates SET name = ?, text = ?, updated_at = ? WHERE id = ?",
            (name, text, iso(now_utc()), template_id),
        )

    def delete_template(self, template_id: int) -> None:
        self.execute("DELETE FROM templates WHERE id = ?", (template_id,))
