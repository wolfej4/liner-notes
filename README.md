# Liner Notes

A self-hosted dashboard for Spotify listening history, for you and a few other people. Each person
imports their Spotify data export for everything up to today, and Liner Notes records their new plays
automatically. Optional weekly and monthly recap emails summarize what they listened to.

## Setup

1. **Deploy.** In Portainer: Stacks > Add stack > **Repository**, pointing at this repo (the web editor
   can't build images). Under **Environment variables**, add `PUBLIC_URL`, the address people will open
   it at, e.g. `https://music.example.com`. Data goes in the `liner-notes-data` Docker volume.
2. **Create the admin account.** Open the site; the first visit goes to a setup page. If you ran the
   earlier single-user version, its history and Spotify connection move into this account.
3. **Create a Spotify app** at <https://developer.spotify.com/dashboard> (the owner needs Spotify Premium).
   Choose **Web API** and register the redirect URI shown on the admin page
   (`https://music.example.com/auth/callback`). Paste the client ID and secret into the admin page.
4. **Add each person to the Spotify app's allowlist.** In development mode Spotify allows five people per
   app, and each one's Spotify email has to be added under **User Management** in the Spotify dashboard
   before they connect. Otherwise Spotify refuses, and Liner Notes tells them to ask you.
5. **Invite people** from the admin page. With email set up, the invite is sent for you; otherwise you
   get a link to send them. Links work for 7 days.
6. **Optional: email.** Add SMTP settings on the admin page to send invites, password links, and recaps.
   "Send me a test recap" checks everything end to end.
7. **Optional: single sign-on.** Create an OIDC client in your identity provider with the redirect URI
   shown on the admin page (`https://music.example.com/auth/oidc/callback`), then fill in the issuer URL,
   client ID, and secret. Accounts are matched by email; new people still need an invite unless sign-up
   is open.

Liner Notes has its own sign-in, so it doesn't need an authenticating reverse proxy in front of it. If
you keep one on as well, people will sign in twice unless both use the same identity provider.

## Accounts

- **Sign-in:** email and password (scrypt-hashed), single sign-on through any OpenID Connect provider,
  or both. Sign-in is throttled after 5 failed attempts in 15 minutes.
- **Sign-up modes:** invite only (default), open to anyone who can reach the page, or closed.
- **Admins** can invite people, make or remove admins, disable accounts (signs them out and pauses sync),
  create password links, and delete accounts along with their history.
- **Everyone** manages their own Spotify connection, profile, password, and recap emails on the account page.

## Emails

Everyone picks their own on the account page, and every email has a one-click unsubscribe link that turns
them all off.

- **Weekly and monthly recaps.** Weekly recaps cover Monday through Sunday and go out on the day and hour
  set on the admin page; monthly recaps go out on the 1st. Each has total hours compared with the previous
  period, top artists and songs, new artists, and the biggest listening day. Weekly recaps also show the
  same week in earlier years. Nothing is sent for a period with no plays. Monthly is on by default; weekly
  is opt-in.
- **Wrapped is ready.** Once a year on December 1, the year so far with a link into that year's Wrapped.
  On by default.
- **New releases.** When one of a person's 15 most-played artists of the past year puts out an album or
  single, at most one email a day. Opt-in, and needs artwork lookups (below) turned on.

Anyone can preview their own recap and Wrapped email from the account page.

## Wrapped

The dashboard has a Spotify Wrapped-style year in review. Use **Play your Wrapped** under the headline, or
the **Wrapped** link under any year in the Year by year table. It's a set of full-screen slides: minutes
listened (with a month-by-month bar and a comparison to the year before), top artist and top five, song of
the year and top five, the most you played one song in a day, top artist each quarter, new artists
discovered, listening habits, top album, and podcasts. The last slide is a summary you can save as a
1080×1920 image, or share straight from a phone.

Wrapped covers January 1 to December 31, or January 1 to today for the current year. From November on, the
button offers the current year; before that it offers last year. A link ending in `#wrapped=2025` opens that
year directly. Everything is worked out in the browser from the same history as the rest of the dashboard,
and it respects the "Count a play after" setting.

## Artwork and genres

Liner Notes looks up album covers, artist photos, and genres from Spotify in the background, starting
with what people play most, and shares them across everyone on the server. They show up in the rankings,
recent plays, search, the detail panels, and Wrapped, and genres get their own chart under How you listen
and a slide in Wrapped. Spotify's development mode only allows looking things up one at a time, so lookups
are capped at about 360 requests an hour and a big history takes a few days to fill in; the admin page
shows progress and can be turned off there (or with `ARTWORK=false`). Plays from the extended export and
from sync carry Spotify's own song IDs, which makes matching exact; older plays are matched by searching
for the artist and song name, and only accepted when the artist matches.

## Finding things

- **Search** in the top bar (press `/`) covers every artist, song, and album in your history.
- **Detail panels** open for any artist, song, or album: hours and plays over time, first and last play,
  peak month, an artist's top songs and albums, an album's songs, and a song's biggest days. Back returns to
  the panel you came from.
- **On this day** shows what you played on today's date in earlier years.
- **Forgotten favorites** lists songs you played a lot but not once in the past year, and artists you've
  drifted from.

## Spotify playlists

Forgotten favorites and the end of Wrapped each have a button that makes a private Spotify playlist: your
forgotten favorites, or your 50 most played songs of that year. Connections made before playlists existed
need a reconnect from the account page, which says so.

## Compare

People who turn on sharing (account page) can open Compare to see a taste match with anyone else who
shares, the artists they both play and who found them first, top artists side by side, artists worth
swapping, and a leaderboard of everyone's hours this month. Only people who share can see each other, and
only totals and artists are shown, never anyone's play-by-play history.

## Your data

- **Download** your whole history as CSV or JSON from the account page.
- **Back up** the whole database from the admin page. To restore, stop the container and put the file in
  the data volume as `liner-notes.db`.
- **Import from Last.fm or ListenBrainz** on the account page, for listening from before your Spotify
  history starts. Later scrobbles are skipped, and if a Spotify export later covers the same time, the
  scrobbles there are removed, so nothing counts twice. Scrobbles don't record how long a song played, so
  each counts as the song's length when known, or 3.5 minutes. ListenBrainz needs no setup; Last.fm needs
  a free API key on the admin page.

## Home Assistant and other tools

Anyone can create a personal token on the account page. With it, `GET /api/v1/stats` (header
`Authorization: Bearer ln_…`) returns what's playing now, the last song played, and minutes, plays, and top
artist for today, this week, this month, and this year. The account page has a ready-to-paste Home Assistant
REST sensor. Tokens can only read stats. "Now playing" needs a Spotify connection made after this feature
existed; the account page asks for a reconnect when needed.

## Settings

Settings saved on the admin page override the container's environment variables. Environment variables
still work as defaults: `PUBLIC_URL`, `SPOTIFY_CLIENT_ID`, `SPOTIFY_CLIENT_SECRET`, `POLL_MINUTES`,
`SIGNUP_MODE`, `GOOGLE_FONTS`, `TZ`, `SMTP_HOST`, `SMTP_PORT`, `SMTP_SECURITY`, `SMTP_USER`,
`SMTP_PASSWORD`, `SMTP_FROM`, `NEWSLETTER_WEEKDAY` (0 = Monday), `NEWSLETTER_HOUR`, `OIDC_ENABLED`,
`OIDC_LABEL`, `OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET`, `ARTWORK` (artwork and genre lookups,
on by default), `LASTFM_API_KEY`.

## Things Spotify limits

- **Only the last 50 plays are available** from the API, so Liner Notes checks every 10 minutes by default.
  If it's down long enough to miss plays, the dashboard notes the gap; the next export fills it in.
- **Sign-in expires after six months.** Spotify ends refresh tokens six months after consent. Each person
  sees the date and gets a Reconnect button two weeks ahead.
- **Synced plays have less detail** than the export: no skips, shuffle, or device, and play length is the
  full track length. Private sessions and podcasts aren't reported.
- **Quota is shared** across all of a developer account's apps. If it runs out, sync pauses until it resets.
- **Development mode looks things up one at a time.** Since February 2026 Spotify's development mode has no
  batch lookups, so artwork fills in gradually (see Artwork and genres).

## Tests

`pip install -r requirements.txt pytest`, then `pytest -q tests`. Spotify, Last.fm, and ListenBrainz are
replaced with fakes, so the tests need no accounts or network.
