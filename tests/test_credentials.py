"""Pantalla de claves: escribe el .env sin romper lo que ya había y sin mostrar los secrets."""
import pytest
from dotenv import dotenv_values
from fastapi.testclient import TestClient

import app.main as main
from app.envfile import CredentialError, FIELDS, clean, write_env

EXISTING = ("# mis claves\r\nGOOGLE_CLIENT_ID=viejo.apps.googleusercontent.com\r\nGOOGLE_CLIENT_SECRET=viejo\r\n"
            "\r\nPORT=8000\r\n# INSTAGRAM_USER_ID=\r\nWATCH_FOLDER=D:\\clips\\año")


@pytest.fixture
def client(settings, db, fake_platforms):
    app = main.create_app(settings, db, fake_platforms, start_scheduler=False)
    with TestClient(app, base_url="http://localhost:8000") as c:
        yield c


def put(client, name, values, **kw):
    return client.put(f"/api/credentials/{name}", json={"values": values}, **kw)


def field(key):
    return next(f for fs in FIELDS.values() for f in fs if f.key == key)


def test_only_changes_the_given_keys(settings, client):
    settings.env_file.write_bytes(EXISTING.encode())
    r = put(client, "youtube", {"GOOGLE_CLIENT_SECRET": "GOCSPX-nuevo"})
    assert r.json() == {"changed": ["GOOGLE_CLIENT_SECRET"], "missing_credentials": []}
    assert settings.env_file.read_bytes().decode() == EXISTING.replace("SECRET=viejo", "SECRET=GOCSPX-nuevo")
    assert settings.google_client_secret == "GOCSPX-nuevo"  # sin reiniciar
    assert settings.env_file.with_name(".env.bak").read_bytes().decode() == EXISTING


def test_adds_missing_key_after_last_line_without_newline(settings):
    settings.env_file.write_bytes(EXISTING.encode())
    write_env(settings.env_file, {"INSTAGRAM_USER_ID": "17"})
    assert settings.env_file.read_bytes().decode() == EXISTING + "\r\nINSTAGRAM_USER_ID=17\r\n"


def test_backup_keeps_the_first_version(settings):
    settings.env_file.write_text("A=1\n")
    write_env(settings.env_file, {"A": "2"})
    write_env(settings.env_file, {"A": "3"})
    assert settings.env_file.with_name(".env.bak").read_text() == "A=1\n"


def test_same_value_does_not_touch_the_file(settings, client):
    settings.env_file.write_bytes(EXISTING.encode())
    before = settings.env_file.stat().st_mtime_ns
    assert put(client, "tiktok", {"TIKTOK_CLIENT_KEY": "tt-key"}).json()["changed"] == []
    assert settings.env_file.stat().st_mtime_ns == before


def test_first_time_starts_from_the_example(settings, client):
    settings.google_client_id = settings.google_client_secret = ""
    r = put(client, "youtube", {"GOOGLE_CLIENT_ID": "1-a.apps.googleusercontent.com", "GOOGLE_CLIENT_SECRET": "s"})
    assert r.json()["missing_credentials"] == []
    saved = dotenv_values(settings.env_file)
    assert saved["GOOGLE_CLIENT_ID"] == "1-a.apps.googleusercontent.com" and saved["GOOGLE_CLIENT_SECRET"] == "s"
    assert not settings.env_file.with_name(".env.bak").exists()


def test_secrets_never_come_back(client):
    for name, secret in (("instagram", "ig-secret"), ("youtube", "g-secret"), ("tiktok", "tt-secret")):
        r = client.get(f"/api/credentials/{name}")
        assert r.status_code == 200 and secret not in r.text
        assert any(f["secret"] and f["set"] for f in r.json())


@pytest.mark.parametrize("headers", [{"Origin": "https://malo.example"}, {"Host": "malo.example:8000"},
                                     {"Origin": "http://localhost:3000"}])
def test_other_pages_cannot_read_or_change_keys(settings, client, headers):
    assert put(client, "tiktok", {"TIKTOK_CLIENT_KEY": "x"}, headers=headers).status_code == 403
    assert client.get("/api/credentials/tiktok", headers=headers).status_code == 403
    assert not settings.env_file.exists() and settings.tiktok_client_key == "tt-key"


def test_accepts_the_app_itself(client):
    r = put(client, "tiktok", {"TIKTOK_CLIENT_KEY": "nueva"}, headers={"Origin": "http://localhost:8000"})
    assert r.json()["changed"] == ["TIKTOK_CLIENT_KEY"]


def test_rejects_keys_from_another_network(settings, client):
    assert put(client, "tiktok", {"PORT": "1"}).status_code == 400
    assert not settings.env_file.exists()


@pytest.mark.parametrize("key,raw,expected", [
    ("TIKTOK_CLIENT_KEY", "  abc \n", "abc"),
    ("TIKTOK_CLIENT_KEY", "TIKTOK_CLIENT_KEY=abc", "abc"),
    ("TIKTOK_CLIENT_SECRET", '"abc"', "abc"),
    ("INSTAGRAM_USER_ID", "", ""),
    ("INSTAGRAM_REDIRECT_URI", "https://ana.github.io/cb/instagram.html", "https://ana.github.io/cb/instagram.html"),
])
def test_clean_ok(key, raw, expected):
    assert clean(field(key), raw) == expected


@pytest.mark.parametrize("key,raw", [
    ("TIKTOK_CLIENT_KEY", " "), ("TIKTOK_CLIENT_KEY", "a\nPORT=1"), ("TIKTOK_CLIENT_KEY", "a b"),
    ("INSTAGRAM_APP_ID", "abc"), ("GOOGLE_CLIENT_ID", "GOCSPX-x"),
    ("INSTAGRAM_REDIRECT_URI", "http://localhost:8000/auth/instagram/callback"),
    ("INSTAGRAM_REDIRECT_URI", "https://ana.github.io/"),
])
def test_clean_rejects(key, raw):
    with pytest.raises(CredentialError):
        clean(field(key), raw)
