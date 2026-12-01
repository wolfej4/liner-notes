# Liner Notes

A self-hosted dashboard for your Spotify listening history, built for one person or a small group.
Everyone brings in their Spotify data export for the years they've already listened, and Liner Notes
records new plays automatically from then on. Everything is stored on your own server.

## Features

**Dashboard**
- Hours, plays, artists, songs, and albums for all time, any year, recent ranges, or custom dates
- A month-by-month chart colored by each month's top artist, and each top artist's hours year by year
- When you listen (day and hour), how you listen (skips, shuffle, offline, devices, countries, genres),
  and podcasts when there are any
- Search across your whole history, with a detail panel for every artist, song, and album
- Album covers and artist photos throughout
- **On this day**: what you played on today's date in earlier years
- **Forgotten favorites**: songs you played a lot but not once in the past year

**Wrapped**
- A full-screen, Spotify Wrapped-style story for any year: minutes listened, top artists and songs, top
  genres, your most-repeated song in a day, discoveries, habits, top album, and podcasts
- A summary card you can save as an image or share from a phone

**People**
- Accounts with passwords and optional single sign-on (OpenID Connect)
- **Compare**: an opt-in taste match between people, the artists you share and who found them first,
  artists worth swapping, and a monthly leaderboard

**Emails** (optional)
- Weekly and monthly recaps, a yearly "Wrapped is ready" email, and new-release alerts for your top artists

**Your data**
- Download your history as CSV or JSON, and back up the whole database
- Import Last.fm or ListenBrainz scrobbles from before your Spotify history starts
- Make Spotify playlists from your forgotten favorites or a year's top songs
- A read-only stats API with personal tokens, for Home Assistant, MagicMirror, or your own scripts

## Requirements

- Docker with Compose, or any container platform that can build an image from this repository
- A Spotify developer app. Its owner needs Spotify Premium, and in development mode an app can have up to
  five users (see [Spotify's limits](#spotifys-limits))
- Optional: an SMTP server for email, an OpenID Connect provider for single sign-on, and a Last.fm API key
  for Last.fm imports

## Getting started

### 1. Deploy

```sh
git clone <this repository> liner-notes
cd liner-notes
docker compose up -d --build
```

Before starting, open `docker-compose.yml` and set:

- `TZ` to your time zone (an IANA name such as `Europe/Berlin`). It decides when days, weeks, and months
  start, and when emails go out.
- `PUBLIC_URL` to the address people will use, such as `https://music.example.com`. Spotify and single
  sign-on send people back to this address, so it has to match what's in the browser. You can also set it
  later on the admin page.

The compose file publishes the app on port 8089 and keeps its data in a Docker volume named
`liner-notes-data`. To use a folder on the host instead, change the volume line to `/your/folder:/data`.
If your reverse proxy runs on the same machine, set `LISTEN=127.0.0.1:8089` so only it can connect.

**Updating:** the image is built from the repository, so run `docker compose up -d --build` after pulling
changes. A plain `docker compose up -d` keeps using the old image. If you deploy with a tool that redeploys
from Git (Portainer's **Repository** stacks, for example), add `pull_policy: build` under the service so
every redeploy rebuilds the image. Portainer's web editor can't build images, so use a Repository stack.

**Reverse proxy:** put Liner Notes behind any HTTPS reverse proxy, and set `FORWARDED_ALLOW_IPS` to the
proxy's address or network (for example `172.18.0.0/16` for a proxy on a Docker network). Liner Notes only
believes `X-Forwarded-For` and `X-Forwarded-Proto` from those addresses, so nobody connecting directly can
pretend to be someone else; if the proxy isn't listed, the admin page says what to set. Liner Notes has
its own sign-in, so it doesn't need an authenticating proxy; if you keep one anyway, people sign in twice
unless both use the same identity provider.

### 2. Create the admin account

Open the site. The first visit goes to a setup page where you create the first account, which is an admin.
It asks for a setup code, which the container prints in its log when it starts (`docker logs liner-notes`,
or the container's logs in your Docker tool), so only someone with access to the server can claim it.

### 3. Connect Spotify

1. Create an app at <https://developer.spotify.com/dashboard>, choose **Web API**, and add the redirect URI
   shown on the admin page (`<PUBLIC_URL>/auth/callback`).
2. Paste the app's client ID and secret into the admin page.
3. Under **User Management** in the Spotify dashboard, add the Spotify email of each person who will
   connect. Spotify refuses anyone who isn't listed, and Liner Notes tells them to ask the admin.
4. Each person connects Spotify from their account page.

Liner Notes asks Spotify for three permissions: recently played (for syncing), currently playing (for the
stats API), and private playlist editing (for making playlists). If a connection is missing one, for
example because it was made by an older version, the account page asks that person to reconnect.

### 4. Invite people

Invite people from the admin page. With email set up, the invite is sent for you; otherwise you get a link
to send them. Invite links work for 7 days.

### 5. Optional extras

- **Email:** add SMTP settings on the admin page. **Send me a test recap** checks everything end to end.
- **Single sign-on:** create an OpenID Connect client in your identity provider with the redirect URI shown
  on the admin page (`<PUBLIC_URL>/auth/oidc/callback`), then enter the issuer URL, client ID, and secret.
  People who already have an account choose **Link** on their account page; invited people can choose to
  continue with single sign-on from their invite link. Accounts are never matched by email alone, since a
  provider may let people set any address.
- **Last.fm imports:** create a free API account at <https://www.last.fm/api/account/create> and paste its
  API key (not the shared secret) on the admin page. ListenBrainz imports need no setup.

## Adding listening history

- **Spotify's extended streaming history** is the best source: every play since the account was opened,
  with skips, shuffle, devices, and countries. Request it on Spotify's account privacy page. Spotify says
  it can take up to 30 days, but it often arrives sooner. Drop the zip on the dashboard, or the
  `Streaming_History_Audio` JSON files from inside it.
- **Spotify's account data export** works too, but covers only the past year, with less detail.
- **Sync** records new plays every 10 minutes (configurable) once someone connects Spotify.
- **Last.fm and ListenBrainz** scrobbles fill in listening from before the Spotify history starts.

You can add files at any time; duplicates are ignored. Where sources overlap, the richest wins: the
extended export, then the account export, then sync. Scrobbles are only kept for time before any Spotify
data, and if a newer export reaches further back, the scrobbles it now covers are removed, so nothing
counts twice.

## Using Liner Notes

### Dashboard

- **Year bar:** a chip for every year shows its hours. Select one, use the arrow buttons or arrow keys to
  step between years, or pick a shorter range or custom dates from **Other ranges**. The bar stays pinned
  while you scroll.
- **Count a play after** sets how long a song has to play to count as a play. Shorter plays still add to
  hours.
- **Search** (or press `/`) finds any artist, song, or album in your history.
- **Detail panels** open from any artist, song, or album: hours and plays over time, first and last play,
  peak month, an artist's top songs, albums, and genres, an album's songs, and the days a song was played
  most. **Back** returns to the panel you came from.
- **Genres** come from the genres Spotify lists for each artist. An artist with several genres counts
  toward each, and the chart notes how much of the listening it covers.

### Wrapped

Select **Play your Wrapped** under the headline, or **Wrapped** under any year in the Year by year table.
Tap or click the right side to go forward and the left to go back, swipe, or use the arrow keys. Wrapped
covers January 1 to December 31, or January 1 to today for the current year. From November on, the button
offers the current year; before that, the previous one. A link ending in `#wrapped=2025` opens that year
directly.

The last slide has **Save as image** (a 1080×1920 summary card) and, for people connected to Spotify,
**Make a playlist of my top songs** (that year's 50 most played).

### Forgotten favorites

Songs played at least five times but not once in the past year, plus artists you've drifted from.
**Make a Spotify playlist** saves them as a private playlist in your Spotify account.

### Compare

Sharing is off until each person turns it on from their account page. People who share can open
**Compare** to see:

- a taste match with anyone else who shares, for this month, this year, the last 12 months, or all time
- the artists they both play, and who heard each one first
- their top artists side by side, and artists one plays a lot that the other has never played
- a leaderboard of everyone's hours this month

Only people who share can see each other, and only totals and artists are shown, never anyone's
play-by-play history.

## Emails

Each person chooses their own on the account page. Every email includes a one-click unsubscribe link that
turns all of them off.

| Email | When | Default |
|---|---|---|
| Weekly recap | On the weekly day and hour set by the admin, covering Monday to Sunday | Off |
| Monthly recap | On the 1st, around the send hour | On |
| Wrapped is ready | Once a year, in the first days of December | On |
| New releases | When one of a person's 15 most-played artists of the past year releases an album or single; at most one email a day | Off |

Recaps include total hours compared with the previous period, top artists and songs, new artists, the
biggest day, and (weekly) the same week in earlier years. Nothing is sent for a period with no plays.
Anyone can preview their own recap and Wrapped email from the account page. New-release emails need
artwork lookups turned on.

## Artwork and genres

Liner Notes looks up album covers, artist photos, genres, and new releases from Spotify in the background,
most-played first, and shares the results across everyone on the server. Spotify's development mode
only allows looking things up one at a time, so lookups are limited to about 360 requests an hour and a
large history takes a few days to fill in. The admin page shows progress, can start a batch right away,
and can turn lookups off.

Plays from the extended export and from sync include Spotify's own song IDs, so they match exactly. Other
plays are matched by searching for the song and artist, and a result is only accepted when the artist
matches.

## Your data

- **Download** your history from the account page as CSV or JSON. Each play has its time (UTC), how long it
  played, the song, artist, and album, platform, country, skip, shuffle, and offline flags, its source,
  and its Spotify track URI when known.
- **Back up** the whole database from the admin page. The file includes every account and saved secrets, so
  keep it somewhere safe. To restore, stop the container and put the file in the data volume as
  `liner-notes.db`.
- **Import scrobbles** from the account page. Imports run in the background and keep going if you leave the
  page. Scrobbles don't record how long a song played, so each counts as the song's length when the service
  knows it, and 3.5 minutes otherwise.

## Stats API

Anyone can create personal tokens on their account page. A token can only read that person's stats.

```http
GET /api/v1/stats
Authorization: Bearer ln_…
```

```json
{
  "now_playing": {"track": "…", "artist": "…", "album": "…", "image": "https://…", "is_playing": true,
                  "progress_ms": 61000, "duration_ms": 215000, "url": "https://open.spotify.com/track/…"},
  "now_playing_available": true,
  "last_played": {"track": "…", "artist": "…", "album": "…", "image": "https://…", "at": "2025-06-01T21:14:03-05:00"},
  "today":      {"minutes": 84, "hours": 1.4, "plays": 22, "top_artist": "…"},
  "this_week":  {"minutes": 610, "hours": 10.2, "plays": 160, "top_artist": "…"},
  "this_month": {"minutes": 610, "hours": 10.2, "plays": 160, "top_artist": "…"},
  "this_year":  {"minutes": 21540, "hours": 359.0, "plays": 5810, "top_artist": "…"},
  "generated_at": "2025-06-01T21:15:00-05:00"
}
```

`now_playing` is `null` when nothing is playing or the Spotify connection can't report it. It's cached for
15 seconds. Tools that can't send headers can add `?token=…` to the address instead, though a header keeps
the token out of logs.

The account page has a ready-to-paste Home Assistant configuration. In short:

```yaml
rest:
  - resource: https://music.example.com/api/v1/stats
    headers:
      Authorization: !secret liner_notes_token   # "Bearer ln_…" in secrets.yaml
    scan_interval: 60
    sensor:
      - name: "Liner Notes now playing"
        value_template: "{{ value_json.now_playing.track if value_json.now_playing else 'Nothing' }}"
      - name: "Liner Notes hours today"
        value_template: "{{ value_json.today.hours }}"
        unit_of_measurement: "h"
```

## Configuration

Settings saved on the admin page take priority over environment variables. Environment variables set the
starting values.

| Variable | Default | Description |
|---|---|---|
| `PUBLIC_URL` | `http://127.0.0.1:8089` | The address people use. Redirect URIs are built from it. |
| `TZ` | set in `docker-compose.yml` | Time zone for days, weeks, months, and email timing (IANA name). |
| `SIGNUP_MODE` | `invite` | Who can create an account: `invite`, `open`, or `closed`. |
| `GOOGLE_FONTS` | `true` | Load fonts from Google Fonts. `false` uses system fonts. |
| `SPOTIFY_CLIENT_ID` | | Spotify app client ID. |
| `SPOTIFY_CLIENT_SECRET` | | Spotify app client secret. |
| `POLL_MINUTES` | `10` | How often to check Spotify for new plays (2 to 60). |
| `ARTWORK` | `true` | Look up artwork, genres, and new releases from Spotify. |
| `LASTFM_API_KEY` | | Needed for Last.fm imports. |
| `OIDC_ENABLED` | `false` | Show a single sign-on button. |
| `OIDC_LABEL` | `Pocket ID` | Name on the single sign-on button. |
| `OIDC_ISSUER` | | Issuer URL of your identity provider. |
| `OIDC_CLIENT_ID` | | OpenID Connect client ID. |
| `OIDC_CLIENT_SECRET` | | OpenID Connect client secret. |
| `SMTP_HOST` | | Mail server. Email is off until this and `SMTP_FROM` are set. |
| `SMTP_PORT` | `587` | Mail server port. |
| `SMTP_SECURITY` | `starttls` | `starttls`, `ssl`, or `none`. |
| `SMTP_USER` | | Mail login. |
| `SMTP_PASSWORD` | | Mail password. |
| `SMTP_FROM` | | From address, such as `Liner Notes <music@example.com>`. |
| `NEWSLETTER_WEEKDAY` | `0` | Day weekly recaps go out (0 = Monday). |
| `NEWSLETTER_HOUR` | `8` | Hour emails go out (0 to 23). |
| `FORWARDED_ALLOW_IPS` | `127.0.0.1` | Reverse proxy addresses or networks to trust for `X-Forwarded-*` headers. |
| `LISTEN` | `8089` | Where `docker-compose.yml` publishes the app, such as `127.0.0.1:8089` for this machine only. |
| `PUID` / `PGID` | `1000` | User and group the app runs as. The data folder is handed to them at startup. |
| `DATA_DIR` | `/data` | Where the database is kept inside the container. |

The container listens on port 8080 and has a health check at `/healthz`.

## Accounts and security

- **Setup:** creating the first account needs the one-time setup code from the container's log.
- **Sign-in:** email and password (scrypt-hashed, at least 10 characters), single sign-on, or both.
  Sign-in is throttled after 5 failed attempts for one email, or 20 from one address, in 15 minutes.
  Sessions last 30 days. Each single sign-on attempt is tied to the browser that started it.
- **Sign-up:** invite only by default. It can also be open to anyone who can reach the page, or closed.
- **Admins** can invite people, make or remove admins, disable accounts (which signs them out and pauses
  sync), create password links (valid for 2 days), and delete accounts along with their history.
- **Everyone** manages their own Spotify connection, profile, password, emails, sharing, tokens, and data
  on their account page.
- Requests that change anything require a custom header that other sites can't send, which blocks
  cross-site request forgery. Personal tokens only work for the read-only stats API.
- A Spotify connection is only saved to the signed-in account that started it.

## Spotify's limits

- **Only the last 50 plays** are available from Spotify's API, so Liner Notes checks every 10 minutes by
  default. If it's down long enough to miss plays, the dashboard notes the gap; the next export fills it in.
- **Connections expire after six months.** Spotify ends a connection six months after someone signs in.
  Each person sees the date, and a Reconnect button appears two weeks ahead.
- **Synced plays have less detail** than the export: no skips, shuffle, or device, and the play length is
  the full song length. Private sessions and podcasts aren't reported.
- **Development mode** apps need an owner with Spotify Premium, allow up to five users, and can only look
  up one item at a time, which is why artwork fills in gradually.
- **Quota** is shared across all of a developer's apps. If it runs out, syncing and lookups pause until it
  resets.

## Development

```
app/
  main.py          routes and background tasks
  db.py            SQLite schema, migrations, and queries
  spotify.py       Spotify connections, sync, playlists, and catalog requests
  metadata.py      artwork, genres, and new-release lookups
  stats.py         compare, leaderboard, forgotten favorites, and the stats API
  newsletter.py    recap, Wrapped, and new-release emails
  imports.py       Last.fm and ListenBrainz imports
  auth.py, oidc.py accounts, sessions, tokens, and single sign-on
  dashboard.html   the dashboard, a single page
  templates/       account, admin, compare, sign-in pages, and emails
tests/             server tests
```

To run the tests:

```sh
pip install -r requirements.txt pytest
pytest -q tests
```

Spotify, Last.fm, and ListenBrainz are replaced with fakes, so the tests need no accounts or network
access. The database schema upgrades itself on startup, so existing data carries over between versions.
