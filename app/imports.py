"""Importing scrobbles from Last.fm and ListenBrainz, for listening from before the Spotify history starts.

Scrobbles don't say how long a song played, so each one counts as its length when the service knows it
and as 3.5 minutes otherwise. Anything at or after the first Spotify play is skipped (see db.insert_plays),
so nothing is counted twice.
"""
import asyncio
import logging
import time

import httpx

from . import config, db

log = logging.getLogger("liner-notes")

LASTFM = "https://ws.audioscrobbler.com/2.0/"
LISTENBRAINZ = "https://api.listenbrainz.org/1"
GUESS_MS = 210000
SOURCES = {"lastfm": "Last.fm", "listenbrainz": "ListenBrainz"}

_tasks: dict[int, asyncio.Task] = {}


class ImportError_(Exception):
    pass


def make_client(timeout: float = 30) -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=timeout, headers={"User-Agent": "LinerNotes/1.0 (self-hosted)"})


def status(user_id: int) -> dict | None:
    st = db.kv_get(f"import:{user_id}")
    if st and st.get("running") and user_id not in _tasks:
        st.update(running=False, error=st.get("error") or "The import stopped when the server restarted. Start it again to pick up the rest.")
    return st


def _save(user_id: int, **fields) -> None:
    st = db.kv_get(f"import:{user_id}") or {}
    st.update(fields)
    db.kv_set(f"import:{user_id}", st)


def _first_spotify_ms(user_id: int) -> int | None:
    return db.q1("SELECT MIN(t) FROM plays WHERE user_id=? AND x<>?", (user_id, db.SOURCE_SCROBBLE))[0]


async def _get(client, url, params, tries=4):
    for attempt in range(tries):
        try:
            r = await client.get(url, params=params)
        except httpx.HTTPError as e:
            if attempt == tries - 1:
                raise ImportError_(f"Couldn't reach the service ({e.__class__.__name__}).")
            await asyncio.sleep(2 ** attempt)
            continue
        if r.status_code == 429 or r.status_code >= 500:
            await asyncio.sleep(float(r.headers.get("retry-after") or r.headers.get("x-ratelimit-reset-in") or 2 ** (attempt + 1)))
            continue
        return r
    raise ImportError_("The service kept asking to slow down. Try again later.")


async def _lastfm(user_id: int, username: str) -> None:
    key = config.get("lastfm_api_key")
    if not key:
        raise ImportError_("An admin needs to add a Last.fm API key on the admin page first.")
    first = _first_spotify_ms(user_id)
    base = {"method": "user.getrecenttracks", "user": username, "api_key": key, "format": "json", "limit": 200}
    if first:
        base["to"] = first // 1000 - 1
    async with make_client() as client:
        page, pages, added = 1, 1, 0
        while page <= pages:
            r = await _get(client, LASTFM, dict(base, page=page))
            data = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
            if "error" in data:
                if data.get("error") == 6:
                    raise ImportError_(f"Last.fm doesn't have a user called {username}.")
                if data.get("error") == 17:
                    raise ImportError_(f"{username}'s Last.fm listening history is private.")
                raise ImportError_(f"Last.fm said: {data.get('message') or 'error ' + str(data.get('error'))}")
            if r.status_code != 200:
                raise ImportError_(f"Last.fm returned status {r.status_code}.")
            rt = data.get("recenttracks") or {}
            attr = rt.get("@attr") or {}
            pages = int(attr.get("totalPages") or 0)
            tracks = rt.get("track") or []
            if isinstance(tracks, dict):
                tracks = [tracks]
            rows = []
            for tr in tracks:
                if (tr.get("@attr") or {}).get("nowplaying") or not (tr.get("date") or {}).get("uts") or not tr.get("name"):
                    continue
                artist = (tr.get("artist") or {}).get("#text") or (tr.get("artist") or {}).get("name") or "Unknown artist"
                rows.append([int(tr["date"]["uts"]) * 1000, GUESS_MS, "m", tr["name"], artist,
                             (tr.get("album") or {}).get("#text") or "", "Last.fm", "", 0, 0, 0, db.SOURCE_SCROBBLE])
            added += db.insert_plays(user_id, rows)
            _save(user_id, done=page, total=pages, added=added)
            page += 1
            await asyncio.sleep(0.25)  # Last.fm asks for no more than 5 requests a second


async def _listenbrainz(user_id: int, username: str) -> None:
    first = _first_spotify_ms(user_id)
    async with make_client() as client:
        r = await _get(client, f"{LISTENBRAINZ}/user/{username}/listen-count", {})
        if r.status_code == 404:
            raise ImportError_(f"ListenBrainz doesn't have a user called {username}.")
        if r.status_code != 200:
            raise ImportError_(f"ListenBrainz returned status {r.status_code}.")
        total = int(((r.json() or {}).get("payload") or {}).get("count") or 0)
        max_ts = first // 1000 if first else int(time.time()) + 60
        seen, added = 0, 0
        _save(user_id, done=0, total=total, added=0)
        while True:
            r = await _get(client, f"{LISTENBRAINZ}/user/{username}/listens", {"count": 1000, "max_ts": max_ts})
            if r.status_code != 200:
                raise ImportError_(f"ListenBrainz returned status {r.status_code}.")
            listens = ((r.json() or {}).get("payload") or {}).get("listens") or []
            if not listens:
                break
            rows = []
            for ls in listens:
                md = ls.get("track_metadata") or {}
                info = md.get("additional_info") or {}
                if not md.get("track_name") or not ls.get("listened_at"):
                    continue
                ms = int(info.get("duration_ms") or (info.get("duration") or 0) * 1000 or GUESS_MS)
                rows.append([int(ls["listened_at"]) * 1000, ms, "m", md["track_name"], md.get("artist_name") or "Unknown artist",
                             md.get("release_name") or "", "ListenBrainz", "", 0, 0, 0, db.SOURCE_SCROBBLE,
                             db.track_id(info.get("spotify_id") or "")])
            added += db.insert_plays(user_id, rows)
            seen += len(listens)
            new_max = min(int(ls["listened_at"]) for ls in listens)
            if new_max >= max_ts:
                break
            max_ts = new_max
            _save(user_id, done=seen, total=max(total, seen), added=added)
            await asyncio.sleep(0.3)
        _save(user_id, done=max(total, seen), total=max(total, seen), added=added)


async def _run(user_id: int, source: str, username: str) -> None:
    try:
        await (_lastfm if source == "lastfm" else _listenbrainz)(user_id, username)
        st = db.kv_get(f"import:{user_id}") or {}
        _save(user_id, running=False, finished=time.time(), error=None)
        log.info("import from %s for user %s finished: %s new plays", source, user_id, st.get("added", 0))
    except asyncio.CancelledError:
        _save(user_id, running=False, error="Stopped.")
        raise
    except ImportError_ as e:
        _save(user_id, running=False, error=str(e))
    except Exception as e:
        log.exception("import failed")
        _save(user_id, running=False, error=f"The import failed ({e.__class__.__name__}).")
    finally:
        _tasks.pop(user_id, None)


def start(user_id: int, source: str, username: str) -> dict:
    if source not in SOURCES:
        raise ImportError_("Choose Last.fm or ListenBrainz.")
    username = str(username or "").strip()
    if not username or len(username) > 64 or "/" in username:
        raise ImportError_("Enter your username on that service.")
    if source == "lastfm" and not config.get("lastfm_api_key"):
        raise ImportError_("An admin needs to add a Last.fm API key on the admin page first.")
    if user_id in _tasks:
        raise ImportError_("An import is already running.")
    db.kv_set(f"import:{user_id}", {"source": source, "label": SOURCES[source], "username": username, "running": True,
                                    "started": time.time(), "done": 0, "total": 0, "added": 0, "error": None})
    _tasks[user_id] = asyncio.create_task(_run(user_id, source, username))
    return status(user_id)


def stop(user_id: int) -> None:
    task = _tasks.get(user_id)
    if task:
        task.cancel()
