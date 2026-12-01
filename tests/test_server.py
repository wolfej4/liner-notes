"""Server tests. Spotify, Last.fm and ListenBrainz are replaced by fakes; run with: pytest -q tests"""
import asyncio
import csv
import io
import json
import os
import sqlite3
import tempfile
import time

import httpx
import pytest

os.environ["DATA_DIR"] = tempfile.mkdtemp()
os.environ["TZ"] = "America/Chicago"

from fastapi.testclient import TestClient  # noqa: E402

from app import config, db, imports, main, metadata, newsletter, spotify, stats  # noqa: E402

H = {"X-Liner-Notes": "1"}
DAY = 86400000
NOW = int(time.time() * 1000)
TID = "4uLU6hMCjMI75M1A2tKUQC"  # any 22-character ID


# ---------------------------------------------------------------- fake services

CALLS = []


APP_TOKEN_REFUSED = {"on": False}


def fake_spotify(request: httpx.Request) -> httpx.Response:
    path, q = request.url.path, dict(request.url.params)
    CALLS.append((request.method, path, q, request.headers.get("authorization")))
    if APP_TOKEN_REFUSED["on"] and request.headers.get("authorization") == "Bearer app" and not path.startswith("/api/"):
        return httpx.Response(403, json={"error": {"status": 403, "message": "Forbidden"}})
    if path == "/api/token":
        return httpx.Response(200, json={"access_token": "app", "expires_in": 3600})
    if path == "/v1/search" and q.get("type") == "track":
        name = "Song A" if "Song A" in q["q"] else "Other"
        return httpx.Response(200, json={"tracks": {"items": [{
            "id": "S" * 22, "name": name, "artists": [{"name": "Artist One", "id": "A1"}],
            "album": {"name": "Album One", "images": [{"url": "https://i.scdn.co/big", "width": 640},
                                                      {"url": "https://i.scdn.co/mid", "width": 300}]}}]}})
    if path == "/v1/search" and q.get("type") == "artist":
        return httpx.Response(200, json={"artists": {"items": [
            {"id": "A2", "name": "Artist Two", "genres": ["dream pop"], "images": [{"url": "https://i.scdn.co/a2", "width": 320}]}]}})
    if path.startswith("/v1/tracks/"):
        return httpx.Response(200, json={"id": path.rsplit("/", 1)[1], "name": "Song A", "artists": [{"name": "Artist One", "id": "A1"}],
                                         "album": {"name": "Album One", "images": [{"url": "https://i.scdn.co/mid", "width": 300}]}})
    if path == "/v1/artists/A1":
        return httpx.Response(200, json={"id": "A1", "name": "Artist One", "genres": ["indie rock", "folk"],
                                         "images": [{"url": "https://i.scdn.co/a1", "width": 320}]})
    if path.startswith("/v1/artists/") and path.endswith("/albums"):
        today = time.strftime("%Y-%m-%d")
        return httpx.Response(200, json={"items": [
            {"id": "NEW1", "name": "Fresh Single", "album_type": "single", "release_date": today, "release_date_precision": "day",
             "images": [], "external_urls": {"spotify": "https://open.spotify.com/album/NEW1"}},
            {"id": "OLD1", "name": "Old Album", "album_type": "album", "release_date": "2001-01-01", "release_date_precision": "day"}]})
    if path == "/v1/me/player/recently-played":
        return httpx.Response(200, json={"items": [{"played_at": "2026-11-30T12:00:00Z", "track": {
            "id": "R" * 22, "name": "Synced Song", "duration_ms": 180000, "artists": [{"name": "Sync Artist", "id": "SA"}],
            "album": {"name": "Sync LP", "images": [{"url": "https://i.scdn.co/sync", "width": 300}]}}}]})
    if path == "/v1/me/player/currently-playing":
        return httpx.Response(200, json={"is_playing": True, "progress_ms": 1000, "item": {
            "name": "Now Song", "duration_ms": 200000, "artists": [{"name": "Artist One"}],
            "album": {"name": "Album One", "images": [{"url": "https://i.scdn.co/now"}]}}})
    if path == "/v1/me/playlists" and request.method == "POST":
        return httpx.Response(201, json={"id": "PL1", "external_urls": {"spotify": "https://open.spotify.com/playlist/PL1"}})
    if path == "/v1/playlists/PL1/items":
        return httpx.Response(201, json={"snapshot_id": "x"})
    return httpx.Response(404, json={})


def fake_scrobbles(request: httpx.Request) -> httpx.Response:
    q = dict(request.url.params)
    if request.url.host == "ws.audioscrobbler.com":
        if q.get("user") == "nobody":
            return httpx.Response(200, json={"error": 6, "message": "User not found"})
        page = int(q["page"])
        base = 1500000000 - page * 1000
        return httpx.Response(200, json={"recenttracks": {"@attr": {"page": str(page), "totalPages": "2"}, "track": [
            {"name": f"Old Song {page}-{i}", "artist": {"#text": "Scrobble Artist"}, "album": {"#text": "LP"},
             "date": {"uts": str(base - i * 300)}} for i in range(3)] + [
            {"name": "Playing", "artist": {"#text": "X"}, "@attr": {"nowplaying": "true"}}]}})
    if request.url.path.endswith("/listen-count"):
        return httpx.Response(200, json={"payload": {"count": 2}})
    if request.url.path.endswith("/listens"):
        if int(q["max_ts"]) <= 1400000000:
            return httpx.Response(200, json={"payload": {"listens": []}})
        return httpx.Response(200, json={"payload": {"listens": [
            {"listened_at": 1400000500, "track_metadata": {"track_name": "LB Song", "artist_name": "LB Artist",
                                                          "additional_info": {"duration_ms": 180000, "spotify_id": f"https://open.spotify.com/track/{TID}"}}},
            {"listened_at": 1400000000, "track_metadata": {"track_name": "LB Song 2", "artist_name": "LB Artist"}}]}})
    return httpx.Response(404)


@pytest.fixture(scope="module")
def client():
    spotify.make_client = lambda timeout=20: httpx.AsyncClient(transport=httpx.MockTransport(fake_spotify), timeout=timeout)
    imports.make_client = lambda timeout=30: httpx.AsyncClient(transport=httpx.MockTransport(fake_scrobbles), timeout=timeout)
    with TestClient(main.app) as c:
        bad = c.post("/api/setup", json={"email": "jacob@example.com", "name": "Jacob", "password": "correct horse 1",
                                         "code": "WRONG-CODE-0000"}, headers=H)
        assert bad.status_code == 403 and main.auth.user_count() == 0
        r = c.post("/api/setup", json={"email": "jacob@example.com", "name": "Jacob", "password": "correct horse 1",
                                       "code": main.auth.setup_code().lower().replace("-", " ")}, headers=H)
        assert r.status_code == 200 and db.kv_get("setup_code") is None
        config.save({"spotify_client_id": "id", "spotify_client_secret": "secret", "lastfm_api_key": "k"})
        yield c


def row(t, tr="Song A", ar="Artist One", ms=200000, x=1, u=None, al="Album One"):
    r = [t, ms, "m", tr, ar, al, "iOS", "US", 0, 0, 0, x]
    if u is not None:
        r.append(u)
    return r


def uid(email="jacob@example.com"):
    return db.q1("SELECT id FROM users WHERE email=?", (email,))["id"]


# ---------------------------------------------------------------- tests

def test_records_keep_spotify_ids_but_send_twelve_columns(client):
    rows = [row(NOW - 400 * DAY + i * 3600000, u=f"spotify:track:{TID}") for i in range(8)]
    rows += [row(NOW - 2 * DAY, tr="Other", ar="Artist Two", u="")]
    assert client.post("/api/records", json={"rows": rows}, headers=H).json()["added"] == 9
    assert db.q1("SELECT COUNT(*) FROM plays WHERE u=?", (TID,))[0] == 8
    got = client.get("/api/records").json()
    assert len(got["rows"][0]) == 12
    # An old-format upload (12 values) still works, and re-adding with IDs fills them in.
    client.post("/api/records", json={"rows": [row(NOW - 3 * DAY, tr="Third")]}, headers=H)
    client.post("/api/records", json={"rows": [row(NOW - 3 * DAY, tr="Third", u=TID)]}, headers=H)
    assert db.q1("SELECT u FROM plays WHERE tr='Third'")["u"] == TID


def test_scrobbles_only_fill_time_before_spotify(client):
    me = uid()
    first = db.q1("SELECT MIN(t) FROM plays WHERE user_id=?", (me,))[0]
    added = db.insert_plays(me, [row(first - DAY, tr="Before", x=3), row(first + DAY, tr="After", x=3)])
    assert added == 1
    reset = db.q1("SELECT data_reset FROM users WHERE id=?", (me,))[0]
    # A new Spotify export that reaches further back removes scrobbles it now covers.
    db.insert_plays(me, [row(first - 2 * DAY, tr="Earlier export", x=1)])
    assert db.q1("SELECT COUNT(*) FROM plays WHERE tr='Before'")[0] == 0
    assert db.q1("SELECT data_reset FROM users WHERE id=?", (me,))[0] == reset + 1


def test_artwork_lookups(client):
    done = asyncio.run(metadata.enrich_once(budget=20, spacing=0))
    assert done["artists"] >= 2 and done["tracks"] >= 2
    # A song with a stored ID is fetched directly, not searched.
    assert any(p == f"/v1/tracks/{TID}" for _, p, _, _ in CALLS)
    m = client.post("/api/meta", json={"artists": ["Artist One", "Artist Two", "Nobody"],
                                       "tracks": [["Artist One", "Song A"]], "albums": [["Artist One", "Album One"]]},
                    headers=H).json()
    assert m["artists"]["Artist One"]["genres"] == ["indie rock", "folk"]
    assert m["artists"]["Artist Two"]["image"] == "https://i.scdn.co/a2"
    assert m["tracks"]["Artist One\u0001Song A"]["image"] == "https://i.scdn.co/mid"
    assert m["albums"]["Artist One\u0001Album One"] == "https://i.scdn.co/mid"
    assert "Nobody" not in m["artists"]
    assert client.get("/api/genres").json()["artists"]["Artist One"] == ["indie rock", "folk"]
    prog = metadata.progress()
    assert prog["tracks"]["tried"] >= 2


def test_rate_limit_is_raised(client):
    def limited(request):
        return httpx.Response(429, headers={"retry-after": "42"})
    old = spotify.make_client
    spotify.make_client = lambda timeout=20: httpx.AsyncClient(transport=httpx.MockTransport(limited))
    try:
        with pytest.raises(spotify.RateLimited) as e:
            asyncio.run(spotify.api_get("/artists/A1"))
        assert e.value.retry_after == 42
    finally:
        spotify.make_client = old


def connect_spotify(user_id, scopes=spotify.SCOPE):
    db.run("INSERT OR REPLACE INTO spotify(user_id, access_token, refresh_token, expires_at, consented_at, scopes) "
           "VALUES(?,?,?,?,?,?)", (user_id, "tok", "ref", time.time() + 3600, time.time(), scopes))


def test_tokens_and_stats_endpoint(client):
    me = uid()
    raw = client.post("/api/account/tokens", json={"name": "Home Assistant"}, headers=H).json()["link"]
    assert raw.startswith("ln_")
    anon = TestClient(main.app)
    assert anon.get("/api/v1/stats").status_code == 401
    assert anon.get("/api/v1/stats", headers={"Authorization": "Bearer ln_wrong"}).status_code == 401
    connect_spotify(me, "user-read-recently-played")
    st = anon.get("/api/v1/stats", headers={"Authorization": f"Bearer {raw}"}).json()
    assert st["now_playing"] is None and st["now_playing_available"] is False
    assert st["last_played"]["track"]
    main._now_playing.clear()
    connect_spotify(me)
    st = anon.get(f"/api/v1/stats?token={raw}").json()
    assert st["now_playing"]["track"] == "Now Song" and st["now_playing_available"] is True
    assert set(st["today"]) == {"minutes", "hours", "plays", "top_artist"}
    assert db.q1("SELECT last_used FROM api_tokens")["last_used"]
    # Tokens can't do anything but read stats.
    assert anon.get("/api/records", headers={"Authorization": f"Bearer {raw}"}).status_code == 401


def test_forgotten_and_playlists(client):
    me = uid()
    f = client.get("/api/forgotten").json()
    assert f["songs"][0]["tr"] == "Song A" and f["songs"][0]["plays"] == 8
    assert f["songs"][0]["image"] == "https://i.scdn.co/mid"
    connect_spotify(me, "user-read-recently-played")
    r = client.post("/api/playlist", json={"kind": "forgotten"}, headers=H)
    assert r.status_code == 502 and "Reconnect" in r.json()["detail"]
    connect_spotify(me)
    r = client.post("/api/playlist", json={"kind": "forgotten"}, headers=H).json()
    assert r["url"].endswith("/PL1") and r["count"] == 1
    adds = [q for m, p, q, _ in CALLS if p == "/v1/playlists/PL1/items"]
    assert adds
    year = time.localtime((NOW - 2 * DAY) / 1000).tm_year
    assert client.post("/api/playlist", json={"kind": "year", "year": year}, headers=H).json()["count"] >= 1


def test_compare_and_leaderboard(client):
    friend = main.auth.create_user("aaron@example.com", "Aaron", "another password 1")
    db.insert_plays(friend, [row(NOW - DAY - i * 60000, tr="Other", ar="Artist Two") for i in range(5)]
                    + [row(NOW - 500 * DAY, tr="Old", ar="Artist One")]
                    + [row(NOW - DAY, tr="X", ar="Only Aaron", ms=900000)])
    page = client.get("/compare").text
    assert "Turn on sharing" in page
    client.post("/api/account/sharing", json={"share": True}, headers=H)
    assert "No one else here is sharing" in client.get("/compare").text
    db.run("UPDATE users SET share_stats=1 WHERE id=?", (friend,))
    page = client.get(f"/compare?person={friend}&range=all").text
    assert "taste match with Aaron" in page and "What you both play" in page and "Only Aaron" in page
    assert "Leaderboard" in page
    r = stats.compare(uid(), friend, "all")
    assert 0 < r["score"] <= 100 and r["for_me"][0]["name"] == "Only Aaron"
    one = next(a for a in r["both"] if a["name"] == "Artist One")
    assert one["first"]["them"] == NOW - 500 * DAY < one["first"]["me"]  # Aaron heard them first
    assert "Aaron found them first" in page


def test_export_and_backup(client):
    csv_text = client.get("/api/export?format=csv").text
    rows = list(csv.reader(io.StringIO(csv_text)))
    assert rows[0][0] == "time_utc" and len(rows) - 1 == db.q1("SELECT COUNT(*) FROM plays WHERE user_id=?", (uid(),))[0]
    assert any(r[-1] == f"spotify:track:{TID}" for r in rows[1:])
    data = json.loads(client.get("/api/export?format=json").text)
    assert data[0]["track"] and "spotify_track_uri" in data[0]
    r = client.get("/admin/backup")
    assert r.status_code == 200
    path = os.path.join(tempfile.mkdtemp(), "b.db")
    open(path, "wb").write(r.content)
    assert sqlite3.connect(path).execute("SELECT COUNT(*) FROM users").fetchone()[0] == 2
    assert not [f for f in os.listdir(db.DATA_DIR) if f.startswith("tmp")]


def wait_import(user_id):
    for _ in range(200):
        st = imports.status(user_id)
        if st and not st["running"]:
            return st
        time.sleep(0.05)
    raise AssertionError("import didn't finish")


def test_imports(client):
    friend = uid("aaron@example.com")
    me = uid()
    r = client.post("/api/import", json={"source": "lastfm", "username": "nobody"}, headers=H)
    assert r.status_code == 200
    assert "doesn't have a user" in wait_import(me)["error"]
    client.post("/api/import", json={"source": "lastfm", "username": "jacob"}, headers=H)
    st = wait_import(me)
    assert st["error"] is None and st["added"] == 6, st
    assert db.q1("SELECT COUNT(*) FROM plays WHERE user_id=? AND x=3", (me,))[0] == 6
    # ListenBrainz: the listen that has a duration keeps it, and its Spotify ID is kept too.
    db.run("DELETE FROM plays WHERE user_id=?", (friend,))
    with TestClient(main.app) as c2:
        c2.post("/api/login", json={"email": "aaron@example.com", "password": "another password 1"}, headers=H)
        c2.post("/api/import", json={"source": "listenbrainz", "username": "aaron"}, headers=H)
        st = wait_import(friend)
    assert st["added"] == 2, st
    assert db.q1("SELECT ms, u FROM plays WHERE user_id=? AND tr='LB Song'", (friend,))["u"] == TID
    assert db.q1("SELECT ms FROM plays WHERE user_id=? AND tr='LB Song 2'", (friend,))["ms"] == imports.GUESS_MS


def test_emails(client):
    me = main.auth.get_user(uid())
    w = newsletter.render_wrapped(me)
    assert "Wrapped is ready" in w["subject"] and "#wrapped=" in w["html"] and "#wrapped=" in w["text"]
    db.run("UPDATE users SET news_releases=1 WHERE id=?", (me["id"],))
    asyncio.run(metadata.check_releases(spacing=0))
    found = metadata.new_releases_for(me["id"], time.strftime("%Y-%m-%d"))
    assert [r["name"] for r in found] == ["Fresh Single"]
    msg = newsletter.render_releases(me, found)
    assert "Fresh Single" in msg["html"] and msg["subject"].startswith("New from")
    sent = []
    newsletter.mailer.configured = lambda: True

    async def fake_send(to, subject, text, html=None, headers=None):
        sent.append(subject)
    newsletter.mailer.send_async = fake_send
    asyncio.run(newsletter.run_due())
    assert any(s.startswith("New from") for s in sent)
    sent.clear()
    asyncio.run(newsletter.run_due())
    assert not any(s.startswith("New from") for s in sent)  # never the same release twice
    # Weekly recaps include the same week in past years when there was listening then.
    from datetime import datetime, timedelta
    t0 = datetime.now(config.tz()) - timedelta(days=372)
    db.insert_plays(me["id"], [row(int(t0.timestamp() * 1000), tr="Throwback Song", ar="Artist One", x=1)])
    recap = newsletter.render(me, "week", when=datetime.now(config.tz()))
    assert "This week in past years" in recap["html"] and "Throwback Song" in recap["text"]


def test_unsubscribe_turns_everything_off(client):
    me = main.auth.get_user(uid())
    client.post(f"/unsubscribe/{me['unsub_token']}")
    u = main.auth.get_user(me["id"])
    assert (u["news_weekly"], u["news_monthly"], u["news_wrapped"], u["news_releases"]) == (0, 0, 0, 0)


def test_pages_render(client):
    for path in ("/account", "/admin", "/compare", "/newsletter/preview?kind=wrapped", "/newsletter/preview?kind=week", "/"):
        r = client.get(path)
        assert r.status_code == 200, path
    acct = client.get("/account").text
    assert "Home Assistant example" in acct and "/api/v1/stats" in acct and "Download as CSV" in acct
    admin = client.get("/admin").text
    assert "Artwork and genres" in admin and "Last.fm API key" in admin and "Download a backup" in admin


def test_migrates_an_old_database(tmp_path, monkeypatch):
    path = tmp_path / "liner-notes.db"
    con = sqlite3.connect(path)
    con.executescript("""
      CREATE TABLE users(id INTEGER PRIMARY KEY, email TEXT NOT NULL UNIQUE, name TEXT NOT NULL DEFAULT '', password_hash TEXT,
        oidc_sub TEXT UNIQUE, is_admin INTEGER NOT NULL DEFAULT 0, disabled INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL,
        last_login REAL, news_weekly INTEGER NOT NULL DEFAULT 0, news_monthly INTEGER NOT NULL DEFAULT 1, last_weekly TEXT,
        last_monthly TEXT, unsub_token TEXT NOT NULL, data_version INTEGER NOT NULL DEFAULT 0, data_reset INTEGER NOT NULL DEFAULT 0);
      CREATE TABLE spotify(user_id INTEGER PRIMARY KEY, access_token TEXT, refresh_token TEXT, expires_at REAL NOT NULL DEFAULT 0,
        consented_at REAL, display_name TEXT, needs_reconnect INTEGER NOT NULL DEFAULT 0, last_sync REAL, last_error TEXT,
        api_newest INTEGER NOT NULL DEFAULT 0, gaps TEXT NOT NULL DEFAULT '[]');
      CREATE TABLE plays(user_id INTEGER NOT NULL, t INTEGER NOT NULL, ms INTEGER NOT NULL, k TEXT NOT NULL, tr TEXT NOT NULL,
        ar TEXT NOT NULL, al TEXT NOT NULL DEFAULT '', pf TEXT NOT NULL DEFAULT '', cc TEXT NOT NULL DEFAULT '',
        sk INTEGER NOT NULL DEFAULT 0, sh INTEGER NOT NULL DEFAULT 0, off INTEGER NOT NULL DEFAULT 0, x INTEGER NOT NULL,
        UNIQUE(user_id, t, ms, tr));
      INSERT INTO users(id, email, created_at, unsub_token) VALUES(1, 'a@b.c', 0, 'x');
      INSERT INTO plays VALUES(1, 1, 1, 'm', 'S', 'A', '', '', '', 0, 0, 0, 1);
    """)
    con.commit(); con.close()
    monkeypatch.setattr(db, "DATA_DIR", tmp_path)
    db.init()
    con = sqlite3.connect(path)
    assert con.execute("SELECT u, (SELECT news_wrapped FROM users) FROM plays").fetchone() == ("", 1)
    assert con.execute("SELECT scopes FROM spotify").fetchall() == []
    db.init()  # running again changes nothing


def test_sync_keeps_ids_and_artwork(client):
    me = uid()
    connect_spotify(me)
    res = asyncio.run(spotify.sync_user(me))
    assert res["ok"] and res["added"] == 1
    assert db.q1("SELECT u FROM plays WHERE tr='Synced Song'")["u"] == "R" * 22
    assert db.q1("SELECT image FROM meta_track WHERE ar='Sync Artist' AND tr='Synced Song'")["image"] == "https://i.scdn.co/sync"


def test_lookups_use_a_connected_persons_sign_in(client):
    """Spotify is phasing out app-only tokens for catalog lookups, so they go through a connected person."""
    me = uid()
    connect_spotify(me)
    db.run("DELETE FROM meta_track"); db.run("DELETE FROM meta_artist")
    APP_TOKEN_REFUSED["on"] = True
    CALLS.clear()
    try:
        done = asyncio.run(metadata.enrich_once(budget=10, spacing=0))
        assert done["tracks"] and db.q1("SELECT COUNT(*) FROM meta_track WHERE image<>''")[0] > 0
        catalog = [auth for m, p, q, auth in CALLS if p.startswith("/v1/") and not p.startswith("/v1/me")]
        assert catalog and all(a == "Bearer tok" for a in catalog)
        # With nobody connected, the refusal is reported clearly instead of silently missing artwork.
        db.run("DELETE FROM spotify")
        with pytest.raises(spotify.SpotifyError, match="refused artwork lookups"):
            asyncio.run(spotify.api_get("/artists/A1"))
    finally:
        APP_TOKEN_REFUSED["on"] = False



# ---------------------------------------------------------------- security regressions

def test_spotify_connection_only_for_the_person_who_started_it(client):
    """Someone can't start a Spotify connection and get another person to approve it onto their account."""
    def fake(req):
        if req.url.path == "/api/token" and b"authorization_code" in req.content:
            return httpx.Response(200, json={"access_token": "a", "refresh_token": "r", "expires_in": 3600, "scope": spotify.SCOPE})
        if req.url.path == "/v1/me":
            return httpx.Response(200, json={"id": "sp", "display_name": "Someone"})
        return fake_spotify(req)
    old = spotify.make_client
    spotify.make_client = lambda timeout=20: httpx.AsyncClient(transport=httpx.MockTransport(fake), timeout=timeout)
    try:
        main.auth.create_user("mallory@example.com", "Mallory", "mallory password 1")
        main.auth.create_user("victim@example.com", "Victim", "victim password 1")
        mallory, victim = TestClient(main.app), TestClient(main.app)
        mallory.post("/api/login", json={"email": "mallory@example.com", "password": "mallory password 1"}, headers=H)
        victim.post("/api/login", json={"email": "victim@example.com", "password": "victim password 1"}, headers=H)
        loc = mallory.get("/spotify/connect", follow_redirects=False).headers["location"]
        state = dict(httpx.URL(loc).params)["state"]
        r = victim.get(f"/auth/callback?code=c&state={state}", follow_redirects=False)
        assert r.status_code == 400 and "different Liner Notes account" in r.text
        assert db.q1("SELECT COUNT(*) FROM spotify WHERE user_id IN (?, ?)", (uid("mallory@example.com"), uid("victim@example.com")))[0] == 0
        # Signed out, the callback asks you to sign in instead of saving anything.
        loc = victim.get("/spotify/connect", follow_redirects=False).headers["location"]
        state = dict(httpx.URL(loc).params)["state"]
        assert TestClient(main.app).get(f"/auth/callback?code=c&state={state}", follow_redirects=False).status_code == 401
        # The person who started it can finish it.
        loc = victim.get("/spotify/connect", follow_redirects=False).headers["location"]
        state = dict(httpx.URL(loc).params)["state"]
        assert victim.get(f"/auth/callback?code=c&state={state}", follow_redirects=False).status_code == 303
        assert db.q1("SELECT user_id FROM spotify WHERE user_id=?", (uid("victim@example.com"),))
    finally:
        spotify.make_client = old


IDP_USER = {}


def idp(req):
    p = req.url.path
    if p.endswith("/.well-known/openid-configuration"):
        return httpx.Response(200, json={"issuer": "https://id.test", "authorization_endpoint": "https://id.test/authorize",
                                         "token_endpoint": "https://id.test/token", "userinfo_endpoint": "https://id.test/userinfo"})
    if p == "/token":
        return httpx.Response(200, json={"access_token": "t"})
    if p == "/userinfo":
        return httpx.Response(200, json=IDP_USER)
    return httpx.Response(404)


@pytest.fixture
def sso(client):
    from app import oidc
    real = httpx.AsyncClient
    oidc.httpx.AsyncClient = lambda **kw: real(transport=httpx.MockTransport(idp), **kw)
    config.save({"oidc_enabled": True, "oidc_issuer": "https://id.test", "oidc_client_id": "cid", "oidc_client_secret": "sec"})
    oidc._discovery.clear()
    yield
    oidc.httpx.AsyncClient = real
    config.save({"oidc_enabled": False})


def sso_round_trip(browser, start="/auth/oidc/login", cookie=True):
    loc = browser.get(start, follow_redirects=False).headers["location"]
    state = dict(httpx.URL(loc).params)["state"]
    if not cookie:
        browser.cookies.clear()  # a fresh browser: drop the sign-in cookie only it would have
    return browser.get(f"/auth/oidc/callback?code=x&state={state}", follow_redirects=False)


def test_sso_never_takes_over_an_account_by_email(sso):
    """A provider user who sets their email to the admin's must not get the admin account, whether or not
    the provider claims the email is verified."""
    for verified in (None, True):
        IDP_USER.clear()
        IDP_USER.update(sub=f"attacker-{verified}", email="jacob@example.com", name="Not Jacob")
        if verified is not None:
            IDP_USER["email_verified"] = verified
        b = TestClient(main.app)
        r = sso_round_trip(b)
        assert r.status_code == 409 and "Link your account first" in r.text
        assert b.get("/api/status").status_code == 401
    assert db.q1("SELECT oidc_sub FROM users WHERE email='jacob@example.com'")["oidc_sub"] is None


def test_sso_sign_in_is_tied_to_the_browser_that_started_it(sso, client):
    IDP_USER.clear(); IDP_USER.update(sub="jacob-sub", email="jacob@example.com", email_verified=True)
    r = sso_round_trip(TestClient(main.app), cookie=False)
    assert r.status_code == 400 and "different browser" in r.text
    # A sign-in someone else started can't be finished in another browser.
    starter, other = TestClient(main.app), TestClient(main.app)
    loc = starter.get("/auth/oidc/login", follow_redirects=False).headers["location"]
    state = dict(httpx.URL(loc).params)["state"]
    assert other.get(f"/auth/oidc/callback?code=x&state={state}", follow_redirects=False).status_code == 400


def test_sso_linking_and_invites(sso, client):
    # Link from the account page while signed in, then sign in with it.
    IDP_USER.clear(); IDP_USER.update(sub="jacob-sub", email="jacob@other.example", name="Jacob")
    r = sso_round_trip(client, "/auth/oidc/login?link=1")
    assert r.status_code == 200 and "Linked" in r.text
    assert db.q1("SELECT oidc_sub FROM users WHERE email='jacob@example.com'")["oidc_sub"] == "jacob-sub"
    fresh = TestClient(main.app)
    assert sso_round_trip(fresh).status_code == 303 and fresh.get("/api/status").json()["user"]["email"] == "jacob@example.com"
    # The same provider account can't be linked to a second Liner Notes account.
    other = TestClient(main.app)
    other.post("/api/login", json={"email": "aaron@example.com", "password": "another password 1"}, headers=H)
    assert sso_round_trip(other, "/auth/oidc/login?link=1").status_code == 409
    # Accepting an invite through single sign-on: the invite link is what counts, not the provider's email.
    raw = client.post("/api/admin/invites", json={"email": "newperson@example.com"}, headers=H).json()["link"].rsplit("/", 1)[1]
    IDP_USER.clear(); IDP_USER.update(sub="new-sub", email="whatever@else.example", name="New Person")
    b = TestClient(main.app)
    assert sso_round_trip(b, f"/auth/oidc/login?invite={raw}").status_code == 303
    assert b.get("/api/status").json()["user"]["email"] == "newperson@example.com"
    assert main.auth.get_token(raw, "invite") is None  # used up
    # Unlinking needs a password to fall back on.
    assert client.post("/api/account/oidc/unlink", headers=H).status_code == 200
    assert b.post("/api/account/oidc/unlink", headers=H).status_code == 400


def test_proxy_note():
    class R:
        def __init__(self, peer, fwd):
            self.client = type("C", (), {"host": peer})()
            self.headers = {"x-forwarded-for": fwd} if fwd else {}
    assert main.proxy_note(R("172.18.0.5", "203.0.113.9")) == "172.18.0.5"  # proxy not trusted
    assert main.proxy_note(R("203.0.113.9", "203.0.113.9")) is None  # trusted: uvicorn swapped in the visitor
    assert main.proxy_note(R("192.168.1.20", "")) is None  # no proxy
