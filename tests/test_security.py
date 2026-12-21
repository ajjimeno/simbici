"""The local server only serves simbici's own page (simbici/netguard.py): no other web site
may drive the trainer over /ws, read settings by DNS rebinding or post cross-site; PIN
guesses under --lan are limited even when sent all at once; settings.json is private."""
import asyncio
import base64
import hashlib
import os
import re
import stat
import sys

import aiohttp
import pytest
from aiohttp.test_utils import TestClient, TestServer, make_mocked_request
from multidict import CIMultiDict

import simbici.server as server
from simbici import config, netguard


class FakeDem:
    def __init__(self, *_a, **_k):
        pass

    def __call__(self, lats, lons):
        return [1000.0] * len(lats)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))
    monkeypatch.setattr(server, "DemSampler", FakeDem)
    monkeypatch.setattr(server, "_failed", netguard.Attempts())
    return tmp_path


def run(coro):
    return asyncio.run(coro)


async def client():
    c = TestClient(TestServer(server.make_app(sim=True)))
    await c.start_server()
    return c


# ------------------------------------------------------------- websocket --

def test_cross_origin_websocket_is_refused(env):
    async def go():
        c = await client()
        try:
            for origin in ("http://attacker.example", "null", f"http://127.0.0.1:{c.port + 1}",
                           f"http://evil.localhost:{c.port}"):
                with pytest.raises(aiohttp.WSServerHandshakeError) as e:
                    await c.ws_connect("/ws", headers={"Origin": origin})
                assert e.value.status == 403, origin
            with pytest.raises(aiohttp.WSServerHandshakeError) as e:
                await c.ws_connect("/ws", headers={"Sec-Fetch-Site": "cross-site"})
            assert e.value.status == 403
            with pytest.raises(aiohttp.WSServerHandshakeError) as e:      # localhost:3000 is "same-site"
                await c.ws_connect("/ws", headers={"Sec-Fetch-Site": "same-site"})
            assert e.value.status == 403
            # simbici's own page, opened as 127.0.0.1 or as localhost; programs send no Origin
            for headers in ({"Origin": f"http://127.0.0.1:{c.port}", "Sec-Fetch-Site": "same-origin"},
                            {"Origin": f"http://localhost:{c.port}", "Host": f"localhost:{c.port}"},
                            {"Origin": f"http://localhost:{c.port}"},          # the other own name, same app
                            {}):
                ws = await c.ws_connect("/ws", headers=headers)
                msg = await ws.receive_json(timeout=5)
                assert msg["type"] == "devices"
                await ws.close()
        finally:
            await c.close()
    run(go())


# ------------------------------------------------------------------ host --

def test_foreign_host_is_refused(env, monkeypatch):
    """DNS rebinding: attacker.example re-resolved to 127.0.0.1 still says Host: attacker.example."""
    monkeypatch.delenv("SIMBICI_ALLOWED_HOSTS", raising=False)

    async def go():
        c = await client()
        try:
            core = c.server.app[server.CORE]
            core.settings.strava_client_secret = "S3CRET"
            for host in (f"attacker.example:{c.port}", "attacker.example", f"127.0.0.1.nip.io:{c.port}",
                         f"192.168.1.20:{c.port}"):            # a LAN address only under --lan
                r = await c.get("/api/settings", headers={"Host": host})
                assert r.status == 421, host
                assert "S3CRET" not in await r.text()
            r = await c.put("/api/settings", json={"rider_weight_kg": 50}, headers={"Host": f"attacker.example:{c.port}"})
            assert r.status == 421 and core.settings.rider_weight_kg != 50
            with pytest.raises(aiohttp.WSServerHandshakeError) as e:
                await c.ws_connect("/ws", headers={"Host": f"attacker.example:{c.port}"})
            assert e.value.status == 421
            for host in (f"127.0.0.1:{c.port}", f"localhost:{c.port}", f"[::1]:{c.port}", "LOCALHOST", "localhost."):
                assert (await c.get("/api/settings", headers={"Host": host})).status == 200, host
            # serve --lan: this computer's network addresses, and names given in SIMBICI_ALLOWED_HOSTS
            core.lan = True
            assert (await c.get("/api/settings", headers={"Host": f"192.168.1.20:{c.port}"})).status == 200
            assert (await c.get("/api/settings", headers={"Host": f"attacker.example:{c.port}"})).status == 421
            monkeypatch.setenv("SIMBICI_ALLOWED_HOSTS", "trainer.home.arpa, other.example")
            assert (await c.get("/api/settings", headers={"Host": f"trainer.home.arpa:{c.port}"})).status == 200
        finally:
            await c.close()
    run(go())


def test_settings_api_cannot_load_code_or_read_the_lan_secret(env):
    async def go():
        c = await client()
        try:
            core = c.server.app[server.CORE]
            server.ensure_pin(core.settings)
            s = await (await c.get("/api/settings")).json()
            assert "network_secret" not in s
            r = await c.put("/api/settings", json={"profile_store": "python:os:getcwd", "network_secret": "x",
                                                   "network_pin": "000000", "rider_weight_kg": 70})
            assert r.status == 200
            assert core.settings.profile_store == "json" and core.settings.network_secret != "x"
            assert core.settings.network_pin != "000000" and core.settings.rider_weight_kg == 70
            assert config.Settings.load().profile_store == "json"
        finally:
            await c.close()
    run(go())


# ------------------------------------------------------------------ csrf --

def test_cross_site_and_simple_posts_are_refused(env):
    async def go():
        c = await client()
        try:
            core = c.server.app[server.CORE]
            core.settings.rider_name = "Me"
            body = '{"name": "pwned"}'
            # fetch(url, {method: 'POST', mode: 'no-cors', body}) from another site
            r = await c.post("/api/group/name", data=body, headers={"Origin": "http://attacker.example",
                                                                    "Content-Type": "text/plain"})
            assert r.status == 403
            r = await c.post("/api/group/name", data=body, headers={"Sec-Fetch-Site": "cross-site",
                                                                    "Content-Type": "application/json"})
            assert r.status == 403
            # even without an Origin: JSON endpoints take JSON only
            for ctype in ("text/plain", "application/x-www-form-urlencoded", "", "application/octet-stream"):
                r = await c.post("/api/group/name", data=body.encode(), headers={"Content-Type": ctype})
                assert r.status == 415, ctype
            r = await c.put("/api/settings", data='{"rider_name": "pwned"}', headers={"Content-Type": "text/plain"})
            assert r.status == 415
            r = await c.post("/api/group/join", data='{"host": "attacker.example", "code": "1"}',
                             headers={"Content-Type": "text/plain;charset=UTF-8"})
            assert r.status == 415 and core.settings.join_host == ""
            assert core.settings.rider_name == "Me"
            # a cross-site file upload (multipart is a "simple" type too) and DELETE
            form = aiohttp.FormData()
            form.add_field("file", b"<gpx/>", filename="x.gpx", content_type="application/octet-stream")
            r = await c.post("/api/routes", data=form, headers={"Origin": "http://attacker.example"})
            assert r.status == 403
            r = await c.delete("/api/routes/abcdef", headers={"Origin": "http://attacker.example"})
            assert r.status == 403
            # simbici's own page still can
            r = await c.post("/api/group/name", json={"name": "Ana"},
                             headers={"Origin": f"http://127.0.0.1:{c.port}", "Sec-Fetch-Site": "same-origin"})
            assert r.status == 200 and core.settings.rider_name == "Ana"
            r = await c.post("/api/group/name", json={"name": "Bea"},
                             headers={"Origin": f"http://localhost:{c.port}", "Host": f"localhost:{c.port}"})
            assert r.status == 200 and core.settings.rider_name == "Bea"
            r = await c.delete("/api/group", headers={"Origin": f"http://127.0.0.1:{c.port}"})
            assert r.status == 200
            # GETs (navigation back from Strava, links) are not affected
            r = await c.get("/api/settings", headers={"Sec-Fetch-Site": "cross-site"})
            assert r.status == 200
        finally:
            await c.close()
    run(go())


# ------------------------------------------------------------- lan pin ---

def test_concurrent_pin_guesses_are_limited(env, monkeypatch):
    """Many /login requests whose bodies arrive late: each counts before its body is read."""
    monkeypatch.setattr(server, "_is_local", lambda r: False)       # a device on the network

    async def go():
        c = await client()
        try:
            core = c.server.app[server.CORE]
            core.settings.network_pin, core.settings.network_secret = "424242", "x" * 32
            n = 40
            guesses = [f"{i:06d}" for i in range(424242 - n + 1, 424242 + 1)]   # the right one last
            conns = []
            for g in guesses:
                r, w = await asyncio.open_connection("127.0.0.1", c.port)
                body = f"pin={g}".encode()
                w.write(f"POST /login HTTP/1.1\r\nHost: 127.0.0.1:{c.port}\r\nContent-Type: "
                        f"application/x-www-form-urlencoded\r\nContent-Length: {len(body)}\r\n\r\n".encode())
                await w.drain()
                conns.append((r, w, body))
            await asyncio.sleep(0.5)          # every handler is waiting for its body
            for _, w, body in conns:
                w.write(body)
            await asyncio.gather(*(w.drain() for _, w, _ in conns))
            heads = []
            for r, w, _ in conns:
                heads.append(await r.read(2000))
                w.close()
            accepted = [h for h in heads if b" 302 " in h.split(b"\r\n")[0]]
            wrong = [h for h in heads if b"Wrong PIN" in h]
            assert not accepted
            assert len(wrong) == netguard.IP_FAILS              # only five were even checked
            assert all(b"Too many" in h for h in heads if h not in wrong)
        finally:
            await c.close()
    run(go())


def test_pin_attempts_are_limited_overall():
    a = netguard.Attempts(per_ip=5, overall=8)
    for i in range(8):
        assert a.take(f"10.0.0.{i}") is not None     # a different address for every guess
    assert a.blocked("10.0.0.99") and a.take("10.0.0.99") is None
    a = netguard.Attempts(per_ip=2, overall=8)
    t = a.take("10.0.0.1")
    a.take("10.0.0.1")
    assert a.blocked("10.0.0.1") and not a.blocked("10.0.0.2")
    a.ok("10.0.0.1", t)                                 # a right PIN clears that address
    assert not a.blocked("10.0.0.1") and len(a.all) == 1


def test_wrong_group_codes_count_before_the_check(env, monkeypatch):
    from simbici import group as groups
    monkeypatch.setattr(server, "_is_local", lambda r: False)
    real_sleep = asyncio.sleep
    monkeypatch.setattr(server.asyncio, "sleep", lambda s: real_sleep(0))

    async def go():
        c = await client()
        try:
            core = c.server.app[server.CORE]
            server.ensure_pin(core.settings)
            core.lan = True
            codes = [f"{i:04d}" for i in range(10)]
            rs = await asyncio.gather(*(c.get("/api/group/ws", headers={groups.CODE_HEADER: k}) for k in codes
                                        if k != core.settings.group_code))
            assert sum(r.status == 401 for r in rs) <= netguard.IP_FAILS
            assert all(r.status in (401, 429) for r in rs)
        finally:
            await c.close()
    run(go())


# ------------------------------------------------------------ file modes --

@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
def test_settings_file_is_private(env):
    os.chmod(env, 0o755)
    s = config.Settings.load()
    s.strava_client_secret = "S3CRET"
    s.save()
    assert stat.S_IMODE(os.stat(env / "settings.json").st_mode) == 0o600
    assert stat.S_IMODE(os.stat(env).st_mode) == 0o700
    assert not [p for p in env.iterdir() if p.name.startswith(".settings")]     # no temp file left
    # a file written by an older simbici is fixed when simbici loads it
    os.chmod(env / "settings.json", 0o644)
    os.chmod(env, 0o755)
    assert config.Settings.load().strava_client_secret == "S3CRET"
    assert stat.S_IMODE(os.stat(env / "settings.json").st_mode) == 0o600
    assert stat.S_IMODE(os.stat(env).st_mode) == 0o700


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
def test_new_home_is_private(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path / "fresh"))
    config.Settings().save()
    assert stat.S_IMODE(os.stat(tmp_path / "fresh").st_mode) == 0o700
    assert stat.S_IMODE(os.stat(tmp_path / "fresh" / "settings.json").st_mode) == 0o600


# ------------------------------------------------- the page's own scripts only --

def _csp(resp):
    return {d.split()[0]: d.split()[1:] for d in resp.headers["Content-Security-Policy"].split("; ")}


def test_the_page_runs_only_its_own_scripts(env):
    async def go():
        c = await client()
        try:
            r = await c.get("/")
            page, csp = await r.text(), _csp(r)
            assert not any("google" in x for v in csp.values() for x in v)
            # the import map is the one inline script, let in by its hash
            inline = page.split('<script type="importmap">')[1].split("</script>")[0]
            digest = base64.b64encode(hashlib.sha256(inline.encode()).digest()).decode()
            assert csp["script-src"] == ["'self'", f"'sha256-{digest}'"]
            assert f"ws://127.0.0.1:{c.port}" in csp["connect-src"]
            assert (await c.get("/static/index.html")).headers["Content-Security-Policy"] == r.headers["Content-Security-Policy"]
            assert csp["object-src"] == csp["base-uri"] == ["'none'"]
            # a rider's own Street View key lets Google's scripts in
            assert (await c.put("/api/settings", json={"google_maps_key": "k"})).status == 200
            assert "https://*.googleapis.com" in _csp(await c.get("/"))["script-src"]
        finally:
            await c.close()
    run(go())


def test_no_inline_event_handlers_in_the_ui():
    """The page's policy blocks inline handler attributes: they would silently do nothing."""
    for p in server.WEB.rglob("*"):
        if p.suffix in (".js", ".html") and "vendor" not in p.parts:
            found = re.search(r"""<[a-z][^<>]*\son[a-z]+=["']""", p.read_text(encoding="utf-8"))
            assert not found, (p.name, found and found[0][-80:])


# ------------------------------------------- who the public services' limits count --

def _req(*forwarded, remote="127.0.0.1"):
    return make_mocked_request("GET", "/", headers=CIMultiDict([("X-Forwarded-For", x) for x in forwarded]),
                               transport=_Peer(remote))


class _Peer:
    def __init__(self, ip):
        self.ip = ip

    def get_extra_info(self, name, default=None):
        return (self.ip, 1) if name == "peername" else default


def test_the_client_address_is_the_one_the_proxy_added():
    who = netguard.client_address
    assert who(_req("6.6.6.6, 203.0.113.9"), True) == "203.0.113.9"
    assert who(_req("6.6.6.6", "203.0.113.9"), True) == "203.0.113.9"      # HAProxy: a line of its own
    assert who(_req("203.0.113.9"), False) == "127.0.0.1"                  # no trusted proxy: not believed
    assert who(_req(), True) == who(_req(""), True) == "127.0.0.1"
    assert who(_req(remote="::ffff:203.0.113.9"), False) == "203.0.113.9"


def test_limits_count_an_ipv6_network_not_its_addresses():
    key = netguard.limit_key
    assert key("2001:db8:1:2::1") == key("2001:db8:1:2:ffff:1:2:3") == "2001:db8:1:2::/64"
    assert key("2001:db8:1:3::1") != key("2001:db8:1:2::1")
    assert key("203.0.113.9") == "203.0.113.9" and key("?") == "?"
