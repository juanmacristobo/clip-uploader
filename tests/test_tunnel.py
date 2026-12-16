import stat
import sys
import textwrap

import httpx
import pytest

from app.tunnel import OneFileServer, Tunnel, TunnelError


@pytest.fixture
def served(video):
    srv = OneFileServer(video)
    srv.start()
    yield srv
    srv.stop()


def test_serves_only_the_file_with_correct_token(served, video):
    base = served.local_url
    r = httpx.get(base + served.path)
    assert r.status_code == 200 and r.content == video.read_bytes()
    assert r.headers["content-type"] == "video/mp4"
    assert httpx.head(base + served.path).status_code == 200
    assert httpx.get(base + "/m/otro-token.mp4").status_code == 404
    assert httpx.get(base + "/").status_code == 404
    assert httpx.get(base + "/api/posts").status_code == 404
    assert httpx.post(base + served.path).status_code == 404


def test_range_requests(served, video):
    r = httpx.get(served.local_url + served.path, headers={"Range": "bytes=10-19"})
    assert r.status_code == 206
    assert r.content == video.read_bytes()[10:20]


def test_token_invalid_after_stop(video):
    srv = OneFileServer(video)
    srv.start()
    path = srv.path
    srv.stop()
    assert srv.token is None
    with pytest.raises(httpx.HTTPError):
        httpx.get(srv.local_url + path, timeout=2)


@pytest.fixture
def fake_cloudflared(tmp_path):
    """Un 'cloudflared' de mentira que imprime una URL como el real y se queda esperando."""
    script = tmp_path / "cloudflared"
    script.write_text(textwrap.dedent(f"""\
        #!{sys.executable}
        import sys, time
        print("INF Requesting new quick Tunnel on trycloudflare.com...", file=sys.stderr, flush=True)
        print("INF |  https://abc-def-ghi.trycloudflare.com  |", file=sys.stderr, flush=True)
        time.sleep(60)
        """))
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return str(script)


@pytest.mark.skipif(sys.platform.startswith("win"), reason="script de prueba POSIX")
def test_tunnel_opens_and_closes(video, fake_cloudflared):
    t = Tunnel(video, cloudflared=fake_cloudflared)
    url = t.open()
    assert url.startswith("https://abc-def-ghi.trycloudflare.com/m/")
    assert url.endswith(".mp4")
    proc = t.cloudflared.proc
    t.close()
    assert proc.poll() is not None  # cloudflared apagado
    assert t.server.token is None   # token invalidado


@pytest.mark.skipif(sys.platform.startswith("win"), reason="script de prueba POSIX")
def test_tunnel_closes_itself_after_max_lifetime(video, fake_cloudflared):
    import time
    t = Tunnel(video, cloudflared=fake_cloudflared, max_lifetime=0.3)
    t.open()
    time.sleep(1)
    assert t.closed and t.server.token is None


def test_missing_cloudflared_gives_clear_error(video):
    t = Tunnel(video, cloudflared="no-existe-cloudflared-xyz")
    with pytest.raises(TunnelError, match="cloudflared"):
        t.open()


@pytest.mark.skipif(sys.platform.startswith("win"), reason="script de prueba POSIX")
def test_cloudflared_failure_shows_useful_error(video, tmp_path):
    script = tmp_path / "cloudflared"
    script.write_text(textwrap.dedent(f"""\
        #!{sys.executable}
        import sys
        print("INF Thank you for trying Cloudflare Tunnel. Doing so, without a Cloudflare account...", file=sys.stderr)
        print("INF Requesting new quick Tunnel on trycloudflare.com...", file=sys.stderr)
        print("ERR failed to request quick Tunnel: Post \\"https://api.trycloudflare.com/tunnel\\": dial tcp: i/o timeout", file=sys.stderr)
        sys.exit(1)
        """))
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    t = Tunnel(video, cloudflared=str(script))
    with pytest.raises(TunnelError) as exc:
        t.open()
    msg = exc.value.message
    assert "failed to request quick Tunnel" in msg and "Thank you" not in msg
    assert "código 1" in msg
    assert t.server.token is None


def test_url_regex_handles_box_line():
    from app.tunnel import URL_RE
    line = "2026-12-10T03:33:40Z INF |  https://Some-Words-Here.trycloudflare.com                    |"
    assert URL_RE.search(line).group(0) == "https://Some-Words-Here.trycloudflare.com"


# --- espera por DNS y túneles nuevos ---

class StubTunnel:
    """Túnel de mentira: cada uno tiene una dirección distinta."""
    made: list["StubTunnel"] = []

    def __init__(self, path, cloudflared):
        self.n = len(StubTunnel.made) + 1
        self.closed = False
        StubTunnel.made.append(self)

    def open(self):
        return f"https://tunel-{self.n}.trycloudflare.com/m/tok.mp4"

    def close(self):
        self.closed = True


@pytest.fixture
def stub_tunnels():
    StubTunnel.made = []
    return StubTunnel


async def _reach_ok(url):
    return None


async def test_open_tunnel_retries_with_new_tunnel_until_dns_resolves(video, stub_tunnels):
    from app.tunnel import open_tunnel
    asked = []

    async def resolver(host, client):
        asked.append(host)
        return host.startswith("tunel-3.")  # los dos primeros nunca aparecen

    async with open_tunnel(video, attempts=3, dns_timeout=0, make_tunnel=stub_tunnels,
                           resolver=resolver, reach=_reach_ok) as url:
        assert url.startswith("https://tunel-3.")
        assert [t.closed for t in stub_tunnels.made] == [True, True, False]
    assert stub_tunnels.made[2].closed
    assert asked == ["tunel-1.trycloudflare.com", "tunel-2.trycloudflare.com", "tunel-3.trycloudflare.com"]


async def test_open_tunnel_gives_up_with_retriable_error(video, stub_tunnels):
    from app.tunnel import open_tunnel

    async def never(host, client):
        return False

    with pytest.raises(TunnelError) as exc:
        async with open_tunnel(video, attempts=2, dns_timeout=0, make_tunnel=stub_tunnels,
                               resolver=never, reach=_reach_ok, fallback=False):
            pass  # pragma: no cover
    assert exc.value.retriable and "Ningún túnel funcionó" in exc.value.message
    assert all(t.closed for t in stub_tunnels.made) and len(stub_tunnels.made) == 2


async def test_open_tunnel_closes_when_body_fails(video, stub_tunnels):
    from app.tunnel import open_tunnel

    async def yes(host, client):
        return True

    with pytest.raises(RuntimeError):
        async with open_tunnel(video, make_tunnel=stub_tunnels, resolver=yes, reach=_reach_ok):
            raise RuntimeError("Instagram falló")
    assert len(stub_tunnels.made) == 1 and stub_tunnels.made[0].closed


async def test_missing_cloudflared_is_not_retried(video):
    from app.tunnel import open_tunnel
    with pytest.raises(TunnelError) as exc:
        async with open_tunnel(video, "no-existe-cloudflared-xyz", fallback=False):
            pass  # pragma: no cover
    assert not exc.value.retriable


async def test_wait_until_reachable_accepts_local_dns_lag(monkeypatch):
    """Si solo falla el DNS de esta PC (y el público ya confirmó), seguimos igual."""
    import respx as _respx
    from app.tunnel import wait_until_reachable
    with _respx.mock:
        _respx.head("https://x.trycloudflare.com/m/t.mp4").mock(
            side_effect=httpx.ConnectError("[Errno 11001] getaddrinfo failed"))
        await wait_until_reachable("https://x.trycloudflare.com/m/t.mp4", timeout=0.1, interval=0.01)


async def test_wait_until_reachable_fails_on_http_errors():
    import respx as _respx
    from app.tunnel import wait_until_reachable
    with _respx.mock:
        _respx.head("https://x.trycloudflare.com/m/t.mp4").mock(return_value=httpx.Response(530))
        with pytest.raises(TunnelError, match="HTTP 530"):
            await wait_until_reachable("https://x.trycloudflare.com/m/t.mp4", timeout=0.1, interval=0.01)


async def test_resolves_publicly_reads_doh_answer():
    import respx as _respx
    from app.tunnel import resolves_publicly
    with _respx.mock:
        _respx.get("https://cloudflare-dns.com/dns-query").mock(return_value=httpx.Response(200, json={"Status": 3}))
        _respx.get("https://dns.google/resolve").mock(return_value=httpx.Response(200, json={
            "Status": 0, "Answer": [{"type": 1, "data": "104.16.230.132"}]}))
        async with httpx.AsyncClient() as client:
            assert await resolves_publicly("x.trycloudflare.com", client)


async def test_falls_back_to_serveo_with_light_copy(video, stub_tunnels, monkeypatch):
    import app.tunnel as tun
    from app.tunnel import open_tunnel
    monkeypatch.setattr(tun, "LIGHT_MIN_BYTES", 10)  # el video de prueba cuenta como "pesado"
    light = video.with_name("clip_liviano.mp4")
    served, msgs = [], []

    def fake_light_copy(src, ffmpeg):
        light.write_bytes(b"liviano")
        return light

    class FakeServeo(StubTunnel):
        def __init__(self, path, ssh):
            served.append(path)
            super().__init__(path, ssh)

        def open(self):
            return "https://abc.serveousercontent.com/m/tok.mp4"

    async def resolver(host, client):
        return "serveo" in host

    async def progress(msg):
        msgs.append(msg)

    async with open_tunnel(video, attempts=2, dns_timeout=0, make_tunnel=stub_tunnels, resolver=resolver,
                           reach=_reach_ok, make_fallback=FakeServeo, light_copy=fake_light_copy,
                           progress=progress) as url:
        assert url.startswith("https://abc.serveousercontent.com/")
        assert served == [light] and light.exists()
    assert not light.exists()  # la copia liviana se borra al cerrar
    assert all(t.closed for t in stub_tunnels.made) and len(stub_tunnels.made) == 3
    assert any("Cloudflare" in m for m in msgs) and any("liviana" in m for m in msgs)
    assert any("serveo" in m for m in msgs)


async def test_small_clip_goes_to_serveo_without_copy(video, stub_tunnels):
    from app.tunnel import open_tunnel
    served = []

    class FakeServeo(StubTunnel):
        def __init__(self, path, ssh):
            served.append(path)
            super().__init__(path, ssh)

        def open(self):
            return "https://abc.serveousercontent.com/m/tok.mp4"

    def no_copy(src, ffmpeg):  # pragma: no cover
        raise AssertionError("no debería hacer copia")

    async def resolver(host, client):
        return "serveo" in host

    async with open_tunnel(video, attempts=1, dns_timeout=0, make_tunnel=stub_tunnels, resolver=resolver,
                           reach=_reach_ok, make_fallback=FakeServeo, light_copy=no_copy) as url:
        assert "serveo" in url and served == [video]


async def test_both_tunnels_fail_gives_retriable_error(video, stub_tunnels):
    from app.tunnel import open_tunnel

    async def never(host, client):
        return False

    with pytest.raises(TunnelError) as exc:
        async with open_tunnel(video, attempts=1, dns_timeout=0, make_tunnel=stub_tunnels, resolver=never,
                               reach=_reach_ok, make_fallback=StubTunnel):
            pass  # pragma: no cover
    assert exc.value.retriable and "Cloudflare:" in exc.value.message and "serveo:" in exc.value.message


def test_serveo_url_regex():
    from app.tunnel import SERVEO_URL_RE
    line = "Forwarding HTTP traffic from https://c5f4d662e74276ff-181-167-27-249.serveousercontent.com"
    assert SERVEO_URL_RE.search(line).group(0).endswith(".serveousercontent.com")
