"""Artwork, genres, and new releases from Spotify's catalog.

Spotify's development mode no longer has batch lookups, so everything here is fetched one item at a
time by a background loop with a small budget per run, starting with what people play most. Results
are cached for everyone on the server, keyed by the artist and song names the dashboard uses.
"""
import asyncio
import json
import logging
import re
import time
import unicodedata

from . import config, db, spotify

log = logging.getLogger("liner-notes")

RUN_EVERY = 600          # seconds between lookup runs
BUDGET = 60              # Spotify requests per run, at most
SPACING = 0.6            # seconds between requests
RETRY_MISSES = 30 * 86400
RELEASE_CHECK_EVERY = 20 * 3600
RELEASE_DAYS = 10        # a release counts as new for this many days after its release date
RELEASE_ARTISTS = 15     # each person's top artists (past year) to watch


def _image(images, want: int = 300) -> str:
    """The smallest image at least `want` pixels wide (Spotify lists the biggest first)."""
    imgs = [i for i in images or [] if i and i.get("url")]
    if not imgs:
        return ""
    big_enough = [i for i in imgs if (i.get("width") or 0) >= want]
    return (big_enough[-1] if big_enough else imgs[0])["url"]


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().casefold()
    return re.sub(r"[^a-z0-9]+", "", s)


def remember_tracks(tracks) -> None:
    """Store artwork from full track objects Spotify already sent (recent plays, lookups)."""
    now = time.time()
    rows = []
    for tr in tracks or []:
        if not tr or not tr.get("name") or not tr.get("artists"):
            continue
        album = tr.get("album") or {}
        rows.append((tr["artists"][0].get("name") or "", tr["name"], tr.get("id") or "",
                     tr["artists"][0].get("id") or "", album.get("name") or "", _image(album.get("images")), now))
    if rows:
        with db.closing(db.connect()) as con, con:
            con.executemany(
                "INSERT INTO meta_track(ar, tr, track_id, artist_id, album, image, fetched_at) VALUES(?,?,?,?,?,?,?)"
                " ON CONFLICT(ar, tr) DO UPDATE SET track_id=excluded.track_id, artist_id=excluded.artist_id,"
                " album=excluded.album, image=excluded.image, fetched_at=excluded.fetched_at", rows)


def _store_track(ar: str, tr: str, found: dict | None) -> None:
    album = (found or {}).get("album") or {}
    artists = (found or {}).get("artists") or [{}]
    db.run("INSERT INTO meta_track(ar, tr, track_id, artist_id, album, image, fetched_at) VALUES(?,?,?,?,?,?,?)"
           " ON CONFLICT(ar, tr) DO UPDATE SET track_id=excluded.track_id, artist_id=excluded.artist_id,"
           " album=excluded.album, image=excluded.image, fetched_at=excluded.fetched_at",
           (ar, tr, (found or {}).get("id") or "", artists[0].get("id") or "", album.get("name") or "",
            _image(album.get("images")), time.time()))


def _store_artist(name: str, found: dict | None) -> None:
    db.run("INSERT INTO meta_artist(name, artist_id, image, genres, fetched_at) VALUES(?,?,?,?,?)"
           " ON CONFLICT(name) DO UPDATE SET artist_id=excluded.artist_id, image=excluded.image,"
           " genres=excluded.genres, fetched_at=excluded.fetched_at",
           (name, (found or {}).get("id") or "", _image((found or {}).get("images"), 160),
            json.dumps((found or {}).get("genres") or []), time.time()))


def _q(s: str) -> str:
    return str(s).replace('"', " ").strip()


async def _find_track(ar: str, tr: str, tid: str) -> dict | None:
    if tid:
        found = await spotify.api_get(f"/tracks/{tid}")
        if found:
            return found
    res = await spotify.api_get("/search", {"q": f'track:"{_q(tr)}" artist:"{_q(ar)}"', "type": "track", "limit": 5})
    want_ar, want_tr = _norm(ar), _norm(tr)
    items = ((res or {}).get("tracks") or {}).get("items") or []
    for it in items:  # only accept a result by the same artist, so a wrong cover never shows up
        if any(_norm(a.get("name")) == want_ar for a in it.get("artists") or []) and _norm(it.get("name")).startswith(want_tr[:12]):
            return it
    for it in items:
        if any(_norm(a.get("name")) == want_ar for a in it.get("artists") or []):
            return it
    return None


async def _find_artist(name: str) -> dict | None:
    row = db.q1("SELECT artist_id FROM meta_track WHERE ar=? AND artist_id<>'' LIMIT 1", (name,))
    if row:
        return await spotify.api_get(f"/artists/{row['artist_id']}")
    res = await spotify.api_get("/search", {"q": f'artist:"{_q(name)}"', "type": "artist", "limit": 5})
    for it in ((res or {}).get("artists") or {}).get("items") or []:
        if _norm(it.get("name")) == _norm(name):
            return it  # search results are full artist objects, with images and genres
    return None


def _todo_artists(limit: int):
    stale = time.time() - RETRY_MISSES
    return [r["ar"] for r in db.q(
        "SELECT p.ar, SUM(p.ms) ms FROM plays p LEFT JOIN meta_artist m ON m.name=p.ar WHERE p.k='m' "
        "AND (m.name IS NULL OR (m.artist_id='' AND (m.fetched_at<? OR EXISTS("
        "  SELECT 1 FROM meta_track t WHERE t.ar=p.ar AND t.artist_id<>'' AND t.fetched_at>m.fetched_at)))) "
        "GROUP BY p.ar ORDER BY ms DESC LIMIT ?", (stale, limit))]


def _todo_tracks(limit: int):
    stale = time.time() - RETRY_MISSES
    return db.q(
        "SELECT p.ar, p.tr, MAX(p.u) u, SUM(p.ms) ms FROM plays p LEFT JOIN meta_track m ON m.ar=p.ar AND m.tr=p.tr "
        "WHERE p.k='m' AND (m.ar IS NULL OR (m.track_id='' AND m.fetched_at<?)) GROUP BY p.ar, p.tr "
        "ORDER BY ms DESC LIMIT ?", (stale, limit))


async def enrich_once(budget: int = BUDGET, spacing: float = SPACING) -> dict:
    """One run of lookups: songs first, since a matched song gives its artist's exact ID (more reliable
    than searching for the artist's name), then artists with what's left."""
    done = {"artists": 0, "tracks": 0}
    for row in _todo_tracks(max(1, budget * 2 // 3)):
        _store_track(row["ar"], row["tr"], await _find_track(row["ar"], row["tr"], row["u"]))
        done["tracks"] += 1
        await asyncio.sleep(spacing)
    for name in _todo_artists(budget - done["tracks"]):
        _store_artist(name, await _find_artist(name))
        done["artists"] += 1
        await asyncio.sleep(spacing)
    return done


def progress() -> dict:
    """For the admin page: how much of everyone's history has artwork so far."""
    t = db.q1("SELECT COUNT(*) total, COUNT(m.ar) tried, SUM(m.image<>'') found FROM "
              "(SELECT DISTINCT ar, tr FROM plays WHERE k='m') p LEFT JOIN meta_track m ON m.ar=p.ar AND m.tr=p.tr")
    a = db.q1("SELECT COUNT(*) total, COUNT(m.name) tried, SUM(m.image<>'') found FROM "
              "(SELECT DISTINCT ar FROM plays WHERE k='m') p LEFT JOIN meta_artist m ON m.name=p.ar")
    return {"tracks": dict(t), "artists": dict(a), "paused_until": db.kv_get("meta_paused_until"),
            "error": db.kv_get("meta_error")}


# ---------------------------------------------------------------- what the dashboard asks for

def lookup(artists, tracks) -> dict:
    """Artwork and genres for names the dashboard is showing. Unknown names are simply left out."""
    out = {"artists": {}, "tracks": {}}
    artists = [str(a) for a in (artists or [])][:400]
    pairs = [(str(p[0]), str(p[1])) for p in (tracks or []) if isinstance(p, (list, tuple)) and len(p) == 2][:400]
    with db.closing(db.connect()) as con:
        for i in range(0, len(artists), 200):
            chunk = artists[i:i + 200]
            for r in con.execute(f"SELECT name, image, genres FROM meta_artist WHERE name IN ({','.join('?' * len(chunk))})", chunk):
                if r["image"] or r["genres"] != "[]":
                    out["artists"][r["name"]] = {"image": r["image"], "genres": json.loads(r["genres"])}
        for ar, tr in pairs:
            r = con.execute("SELECT image, album, track_id FROM meta_track WHERE ar=? AND tr=?", (ar, tr)).fetchone()
            if r and (r["image"] or r["track_id"]):
                out["tracks"][ar + "\u0001" + tr] = {"image": r["image"], "album": r["album"], "id": r["track_id"]}
    return out


def album_art(user_id: int, albums) -> dict:
    out = {}
    for ar, al in [(str(p[0]), str(p[1])) for p in (albums or []) if isinstance(p, (list, tuple)) and len(p) == 2][:200]:
        r = db.q1("SELECT m.image FROM plays p JOIN meta_track m ON m.ar=p.ar AND m.tr=p.tr "
                  "WHERE p.user_id=? AND p.ar=? AND p.al=? AND m.image<>'' LIMIT 1", (user_id, ar, al))
        if r:
            out[ar + "\u0001" + al] = r["image"]
    return out


def genres_for(user_id: int) -> dict:
    """Genres of every artist this person has played, for genre charts."""
    rows = db.q("SELECT m.name, m.genres FROM meta_artist m WHERE m.genres<>'[]' AND m.name IN "
                "(SELECT DISTINCT ar FROM plays WHERE user_id=? AND k='m')", (user_id,))
    return {r["name"]: json.loads(r["genres"]) for r in rows}


def track_ids(user_id: int, pairs) -> list[str]:
    """Spotify IDs for (artist, song) pairs, from stored plays or the artwork cache, in order."""
    ids = []
    for ar, tr in pairs:
        r = db.q1("SELECT u FROM plays WHERE user_id=? AND ar=? AND tr=? AND u<>'' LIMIT 1", (user_id, ar, tr)) \
            or db.q1("SELECT track_id u FROM meta_track WHERE ar=? AND tr=? AND track_id<>''", (ar, tr))
        if r and r["u"] not in ids:
            ids.append(r["u"])
    return ids


async def resolve_ids(user_id: int, pairs, max_lookups: int = 25) -> list[str]:
    """Like track_ids, but looks up a few missing songs on the spot (for making playlists)."""
    lookups = 0
    for ar, tr in pairs:
        known = track_ids(user_id, [(ar, tr)])
        if known or lookups >= max_lookups:
            continue
        miss = db.q1("SELECT 1 FROM meta_track WHERE ar=? AND tr=? AND fetched_at>?", (ar, tr, time.time() - RETRY_MISSES))
        if miss:
            continue
        lookups += 1
        try:
            _store_track(ar, tr, await _find_track(ar, tr, ""))
        except spotify.SpotifyError:
            break
    return track_ids(user_id, pairs)


# ---------------------------------------------------------------- new releases

def watched_artists() -> dict:
    """artist_id -> name for the top artists of everyone who wants release alerts."""
    out = {}
    since = (time.time() - 365 * 86400) * 1000
    for u in db.q("SELECT id FROM users WHERE disabled=0 AND news_releases=1"):
        for r in db.q("SELECT p.ar, m.artist_id FROM plays p JOIN meta_artist m ON m.name=p.ar AND m.artist_id<>'' "
                      "WHERE p.user_id=? AND p.k='m' AND p.t>=? GROUP BY p.ar ORDER BY SUM(p.ms) DESC LIMIT ?",
                      (u["id"], since, RELEASE_ARTISTS)):
            out[r["artist_id"]] = r["ar"]
    return out


async def check_releases(spacing: float = SPACING) -> int:
    found = 0
    due = time.time() - RELEASE_CHECK_EVERY
    for artist_id, name in watched_artists().items():
        row = db.q1("SELECT releases_checked FROM meta_artist WHERE artist_id=? LIMIT 1", (artist_id,))
        if row and row["releases_checked"] > due:
            continue
        data = await spotify.api_get(f"/artists/{artist_id}/albums", {"include_groups": "album,single", "limit": 10})
        for al in (data or {}).get("items") or []:
            if not al.get("id") or al.get("release_date_precision") != "day":
                continue
            _, n = db.run("INSERT OR IGNORE INTO releases(album_id, artist_id, artist, name, kind, date, image, url, found_at)"
                          " VALUES(?,?,?,?,?,?,?,?,?)",
                          (al["id"], artist_id, name, al.get("name") or "", al.get("album_type") or "album",
                           al.get("release_date") or "", _image(al.get("images")),
                           (al.get("external_urls") or {}).get("spotify") or "", time.time()))
            found += n
        db.run("UPDATE meta_artist SET releases_checked=? WHERE artist_id=?", (time.time(), artist_id))
        await asyncio.sleep(spacing)
    return found


def new_releases_for(user_id: int, today: str) -> list[dict]:
    """Releases from this person's top artists, out in the last RELEASE_DAYS days, not yet emailed."""
    from datetime import date, timedelta
    since = (date.fromisoformat(today) - timedelta(days=RELEASE_DAYS)).isoformat()
    ago = (time.time() - 365 * 86400) * 1000
    tops = [r["ar"] for r in db.q("SELECT ar FROM plays WHERE user_id=? AND k='m' AND t>=? GROUP BY ar "
                                  "ORDER BY SUM(ms) DESC LIMIT ?", (user_id, ago, RELEASE_ARTISTS))]
    if not tops:
        return []
    rows = db.q(f"SELECT r.* FROM releases r WHERE r.artist IN ({','.join('?' * len(tops))}) AND r.date>=? AND r.date<=? "
                "AND r.album_id NOT IN (SELECT album_id FROM release_sent WHERE user_id=?) ORDER BY r.date DESC",
                (*tops, since, today, user_id))
    return [dict(r) for r in rows]


# ---------------------------------------------------------------- background loop

async def loop() -> None:
    await asyncio.sleep(60)
    last_releases = 0.0
    while True:
        wait = RUN_EVERY
        try:
            paused = db.kv_get("meta_paused_until") or 0
            if config.get("artwork") and spotify.configured() and time.time() >= paused:
                done = await enrich_once()
                if done["artists"] or done["tracks"]:
                    log.info("artwork: looked up %d artists and %d songs", done["artists"], done["tracks"])
                if time.time() - last_releases > 3600:
                    await check_releases()
                    last_releases = time.time()
                db.kv_del("meta_error")
        except spotify.RateLimited as e:
            until = time.time() + max(e.retry_after, 60)
            db.kv_set("meta_paused_until", until)
            log.info("artwork lookups paused for %d seconds at Spotify's request", e.retry_after)
        except spotify.SpotifyError as e:
            db.kv_set("meta_error", str(e))
            log.warning("artwork lookups: %s", e)
        except Exception:
            log.exception("artwork lookups failed")
        await asyncio.sleep(wait)
