"""Server-side numbers: comparing people, the leaderboard, forgotten favorites, and the stats endpoint."""
import math
import time
from datetime import datetime, timedelta

from . import config, db

COUNTED_MS = 30000  # a play counts after 30 seconds, as in the recap emails


def _ms(d: datetime) -> int:
    return int(d.timestamp() * 1000)


def range_bounds(key: str) -> tuple[int, int, str]:
    """(from_ms, to_ms, label) for the compare page's period choices."""
    now = datetime.now(config.tz())
    end = _ms(now) + 1
    if key == "year":
        return _ms(now.replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0)), end, f"in {now.year}"
    if key == "month":
        return _ms(now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)), end, f"in {now:%B}"
    if key == "all":
        return 0, end, "all time"
    return _ms(now - timedelta(days=365)), end, "in the last 12 months"


def artist_ms(user_id: int, start: int, end: int) -> dict:
    return {r["ar"]: r["ms"] for r in db.q(
        "SELECT ar, SUM(ms) ms FROM plays WHERE user_id=? AND k='m' AND t>=? AND t<? GROUP BY ar", (user_id, start, end))}


def sharing_people(exclude: int | None = None):
    return [dict(r) for r in db.q("SELECT id, name FROM users WHERE share_stats=1 AND disabled=0 AND id<>? ORDER BY name",
                                  (exclude or 0,))]


def compare(me: int, other: int, key: str) -> dict:
    start, end, label = range_bounds(key)
    a, b = artist_ms(me, start, end), artist_ms(other, start, end)
    ta, tb = sum(a.values()) or 1, sum(b.values()) or 1
    # Taste match: cosine similarity of square-rooted listening time, so one obsession doesn't decide it.
    shared = set(a) & set(b)
    dot = sum(math.sqrt(a[k]) * math.sqrt(b[k]) for k in shared)
    na = math.sqrt(sum(a.values())) if a else 0
    nb = math.sqrt(sum(b.values())) if b else 0
    score = round(dot / (na * nb) * 100) if na and nb else 0
    both = sorted(shared, key=lambda k: -min(a[k] / ta, b[k] / tb))[:10]
    firsts = {}
    if both:
        q = f"SELECT ar, MIN(t) t FROM plays WHERE user_id=? AND k='m' AND ar IN ({','.join('?' * len(both))}) GROUP BY ar"
        mine = {r["ar"]: r["t"] for r in db.q(q, (me, *both))}
        theirs = {r["ar"]: r["t"] for r in db.q(q, (other, *both))}
        for k in both:
            firsts[k] = {"me": mine.get(k), "them": theirs.get(k)}
    ever_mine = {r["ar"] for r in db.q("SELECT DISTINCT ar FROM plays WHERE user_id=? AND k='m'", (me,))}
    ever_theirs = {r["ar"] for r in db.q("SELECT DISTINCT ar FROM plays WHERE user_id=? AND k='m'", (other,))}
    top = lambda m, n: sorted(m, key=lambda k: -m[k])[:n]
    return {
        "label": label, "score": score, "my_ms": sum(a.values()), "their_ms": sum(b.values()),
        "shared_count": len(shared), "my_count": len(a), "their_count": len(b),
        "both": [{"name": k, "me": a[k], "them": b[k], "first": firsts.get(k)} for k in both],
        "my_top": [{"name": k, "ms": a[k], "shared": k in b} for k in top(a, 10)],
        "their_top": [{"name": k, "ms": b[k], "shared": k in a} for k in top(b, 10)],
        "for_me": [{"name": k, "ms": b[k]} for k in top(b, 40) if k not in ever_mine][:8],
        "for_them": [{"name": k, "ms": a[k]} for k in top(a, 40) if k not in ever_theirs][:8],
    }


def leaderboard(key: str = "month") -> dict:
    start, end, label = range_bounds(key)
    rows = []
    for u in db.q("SELECT id, name FROM users WHERE share_stats=1 AND disabled=0"):
        tot = db.q1("SELECT COALESCE(SUM(ms),0) ms, COALESCE(SUM(ms>=?),0) plays, COUNT(DISTINCT ar) artists FROM plays "
                    "WHERE user_id=? AND k='m' AND t>=? AND t<?", (COUNTED_MS, u["id"], start, end))
        top = db.q1("SELECT ar FROM plays WHERE user_id=? AND k='m' AND t>=? AND t<? GROUP BY ar ORDER BY SUM(ms) DESC LIMIT 1",
                    (u["id"], start, end))
        rows.append({"id": u["id"], "name": u["name"], "ms": tot["ms"], "plays": tot["plays"],
                     "artists": tot["artists"], "top": top["ar"] if top else None})
    rows.sort(key=lambda r: -r["ms"])
    return {"label": label, "rows": rows}


def forgotten(user_id: int, now_ms: int | None = None) -> dict:
    """Songs and artists played a lot, but not once in the past year."""
    cutoff = (now_ms or int(time.time() * 1000)) - 365 * 86400000
    span = db.q1("SELECT MIN(t) t FROM plays WHERE user_id=? AND k='m'", (user_id,))
    if not span or span["t"] is None or span["t"] > cutoff:
        return {"songs": [], "artists": [], "too_new": True}
    songs = db.q("SELECT ar, tr, SUM(ms>=?) plays, SUM(ms) ms, MAX(t) last FROM plays WHERE user_id=? AND k='m' "
                 "GROUP BY ar, tr HAVING last<? AND plays>=5 ORDER BY plays DESC, ms DESC LIMIT 50",
                 (COUNTED_MS, user_id, cutoff))
    artists = db.q("SELECT ar, SUM(ms) ms, MAX(t) last FROM plays WHERE user_id=? AND k='m' "
                   "GROUP BY ar HAVING last<? AND ms>=7200000 ORDER BY ms DESC LIMIT 12", (user_id, cutoff))
    return {"songs": [dict(r) for r in songs], "artists": [dict(r) for r in artists], "too_new": False}


def year_top_songs(user_id: int, year: int, n: int = 50) -> list[tuple[str, str]]:
    tz = config.tz()
    s, e = _ms(datetime(year, 1, 1, tzinfo=tz)), _ms(datetime(year + 1, 1, 1, tzinfo=tz))
    return [(r["ar"], r["tr"]) for r in db.q(
        "SELECT ar, tr FROM plays WHERE user_id=? AND k='m' AND t>=? AND t<? AND ms>=? GROUP BY ar, tr "
        "ORDER BY COUNT(*) DESC, SUM(ms) DESC LIMIT ?", (user_id, s, e, COUNTED_MS, n))]


def throwbacks(user_id: int, start: datetime, end: datetime, years: int = 10) -> list[dict]:
    """The same stretch of time in earlier years: hours and the top song, for each year with plays."""
    out = []
    for back in range(1, years + 1):
        try:
            s, e = start.replace(year=start.year - back), end.replace(year=end.year - back)
        except ValueError:  # Feb 29
            s, e = (start - timedelta(days=365 * back)), (end - timedelta(days=365 * back))
        tot = db.q1("SELECT COALESCE(SUM(ms),0) ms FROM plays WHERE user_id=? AND k='m' AND t>=? AND t<?",
                    (user_id, _ms(s), _ms(e)))
        if not tot["ms"]:
            continue
        top = db.q1("SELECT ar, tr, COUNT(*) n FROM plays WHERE user_id=? AND k='m' AND t>=? AND t<? AND ms>=? "
                    "GROUP BY ar, tr ORDER BY n DESC, SUM(ms) DESC LIMIT 1", (user_id, _ms(s), _ms(e), COUNTED_MS))
        out.append({"years": back, "year": s.year, "ms": tot["ms"], "track": top["tr"] if top else None,
                    "artist": top["ar"] if top else None, "plays": top["n"] if top else 0})
    return out[:3]


def _span(user_id: int, s: datetime, e: datetime) -> dict:
    tot = db.q1("SELECT COALESCE(SUM(ms),0) ms, COALESCE(SUM(ms>=?),0) plays FROM plays WHERE user_id=? AND k='m' "
                "AND t>=? AND t<?", (COUNTED_MS, user_id, _ms(s), _ms(e)))
    top = db.q1("SELECT ar, SUM(ms) ms FROM plays WHERE user_id=? AND k='m' AND t>=? AND t<? GROUP BY ar "
                "ORDER BY ms DESC LIMIT 1", (user_id, _ms(s), _ms(e)))
    return {"minutes": round(tot["ms"] / 60000), "hours": round(tot["ms"] / 3600000, 1), "plays": tot["plays"],
            "top_artist": top["ar"] if top else None}


def summary(user_id: int) -> dict:
    """What the stats endpoint returns (besides now playing), for Home Assistant and friends."""
    now = datetime.now(config.tz())
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    week = today - timedelta(days=today.weekday())
    month = today.replace(day=1)
    year = today.replace(month=1, day=1)
    last = db.q1("SELECT t, ms, tr, ar, al FROM plays WHERE user_id=? AND k='m' ORDER BY t DESC LIMIT 1", (user_id,))
    last_played = None
    if last:
        art = db.q1("SELECT image FROM meta_track WHERE ar=? AND tr=?", (last["ar"], last["tr"]))
        last_played = {"track": last["tr"], "artist": last["ar"], "album": last["al"] or None,
                       "image": (art["image"] or None) if art else None,
                       "at": datetime.fromtimestamp(last["t"] / 1000, config.tz()).isoformat(timespec="seconds")}
    return {"today": _span(user_id, today, now + timedelta(seconds=1)),
            "this_week": _span(user_id, week, now + timedelta(seconds=1)),
            "this_month": _span(user_id, month, now + timedelta(seconds=1)),
            "this_year": _span(user_id, year, now + timedelta(seconds=1)),
            "last_played": last_played}
