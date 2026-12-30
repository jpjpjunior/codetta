[← Back to the README](../README.md)

# Configuration

## Settings

All optional. Set them under `environment:` in your
`docker-compose.override.yml`.

| Variable | Default | What it does |
|---|---|---|
| `PUID` / `PGID` | `1000` | The user and group Codetta runs as. Match your music files' owner. |
| `CODETTA_PORT` | `8111` | The port inside the container. To use a different port on your server, change the `ports:` mapping instead. |
| `CODETTA_USERNAME` + `CODETTA_PASSWORD` | – | Create the account from here instead of the setup screen. The password can then only be changed here. |
| `CODETTA_AUTH` | `on` | Set to `off` to disable sign-in. **Only** do this if a reverse proxy in front of Codetta already requires a login. |
| `CODETTA_ALLOW_PUBLIC_SETUP` | `off` | The setup screen only works from home networks, Tailscale and the server itself, so nobody on the internet can claim a fresh install. Behind a reverse proxy, the visitor's address the proxy passes on counts. Set to `on` only if you must set up over the internet. |
| `CODETTA_ALLOWED_HOSTS` | – | Comma-separated host names Codetta answers to (e.g. `music-server,192.168.1.50`). Other names are refused, which blocks DNS-rebinding attacks. Recommended if more than your own devices can reach Codetta. Behind a reverse proxy, list the public name; if the proxy replaces the Host header with another dotted name, list that name too. |
| `CODETTA_INDEX_WORKERS` | one fewer than your CPU cores, up to 4 | Helper processes that read your library the first time (or after a big import). 4 read about 3.5× faster than 1. Set `1` on a very small machine to keep memory lowest; they only run while there's a lot to read, then stop. |
| `FORWARDED_ALLOW_IPS` | `127.0.0.1` | Behind a reverse proxy, set this to the proxy's IP so login lockouts see each visitor's real address. |

### Single sign-on (OpenID Connect)

Let people sign in with the account they already have on your sign-in provider: Authentik, Authelia, Keycloak, Pocket ID, Zitadel, Kanidm or anything else that speaks OpenID Connect. The sign-in screen then shows **Sign in with …** under the password form. Passwords keep working, so you can always get in even if the provider is down. Music apps still use each person's app password (Settings → Music apps), because they can't do single sign-on.

In your provider, add an OAuth2/OpenID application for Codetta (confidential client, authorization code flow) with this redirect address:

```
https://<your Codetta address>/api/auth/sso/callback
```

Then set:

| Variable | Default | What it does |
|---|---|---|
| `CODETTA_OIDC_ISSUER` | – | The provider's issuer address, e.g. `https://auth.example.com/application/o/codetta/` (Authentik) or `https://auth.example.com` (Authelia, Pocket ID). Codetta reads the rest from `<issuer>/.well-known/openid-configuration`. Single sign-on is on when this and the client ID are set. |
| `CODETTA_OIDC_CLIENT_ID` + `CODETTA_OIDC_CLIENT_SECRET` | – | The client ID and secret your provider gave the Codetta application. |
| `CODETTA_OIDC_NAME` | `SSO` | The button says "Sign in with" this, e.g. `Authentik`. |
| `CODETTA_OIDC_GROUP` | – | Only people in this group get in, e.g. `codetta`. Without it, everyone your provider lets through does. |
| `CODETTA_OIDC_ADMIN_GROUP` | – | People in this group become library managers: their own account, and they can change the library too (Settings → People shows it). Leaving the group makes them a listener again. Your own provider account signs in as the owner when its username is your Codetta username, and with this set, only from inside the group, so set it if people can choose their own usernames on your provider. |
| `CODETTA_OIDC_NEW_PEOPLE` | `on` | Someone signing in for the first time becomes a listener (they can play music, not change it). Set to `off` to only let in people you've added in Settings → People, matched by username. |
| `CODETTA_OIDC_USERNAME_CLAIM` | `preferred_username` | The claim that holds the username (falls back to `email`). |
| `CODETTA_OIDC_SCOPES` | `openid profile email`, plus `groups` when the provider offers it | The scopes asked for. Groups have to reach Codetta for the two group settings: Authelia and Pocket ID send them with the `groups` scope (asked for automatically), Authentik with `profile`; Keycloak needs a "Group Membership" mapper on the client, with the claim name `groups` and added to the ID token or userinfo (with or without the full path, both work). |
| `CODETTA_OIDC_REDIRECT_URI` | worked out from the address | Set it if Codetta guesses the redirect address wrong behind your proxy (it uses `X-Forwarded-Proto` and `X-Forwarded-Host`). |

Use `https` for the provider: Codetta trusts what its token endpoint says because the connection is encrypted.

| Folder in the container | What's in it |
|---|---|
| `/music` | Your library. Codetta needs read-write access to edit it. |
| `/inbox` (optional) | Where new music lands, e.g. slskd's or your torrent client's downloads folder. The **Inbox** files albums from here into `/music`. Needs read-write access. Without Docker, set `CODETTA_INBOX_DIR` instead. |
| `/config` | Your account, sessions, profile picture, presets, connection choices, Activity, previous covers kept for undo, and the search index (rebuilt automatically if deleted). Include it in your backups, or download one from Settings → Backup. `config-version.json` records which settings layout the folder is in: when an update changes it, Codetta first copies your settings into `backups/` (the last three are kept), and it never changes settings saved by a newer version. |

## Connections (online features)

Codetta is **fully offline unless you opt in**. Online features are called
*connections*, and they're all off until you turn them on. You can do that on
the welcome card after creating your account, any time in
**Settings → Connections**, or with these settings. Setting one locks its
switch in the app, which is handy if you manage everything from your compose file.

| Variable | Default | What it does |
|---|---|---|
| `CODETTA_OFFLINE` | `off` | Set to `on` to block every connection, whatever else is set. The app then never asks. |
| `CODETTA_MUSICBRAINZ` | chosen in the app | `on`/`off`: **Match on MusicBrainz** for album folders (official titles, credits, dates, labels, IDs) and cover art from the Cover Art Archive. Sends the album/artist names you search for and the release IDs you pick to musicbrainz.org and coverartarchive.org. |
| `CODETTA_MUSICBRAINZ_URL` | – | Use your own [MusicBrainz mirror](https://github.com/metabrainz/musicbrainz-docker) instead of musicbrainz.org, e.g. `http://musicbrainz:5000`. No rate limit, and lookups stay on your network (cover art still comes from the Cover Art Archive). |
| `CODETTA_DISCOGS` | chosen in the app | `on`/`off`: **Discogs** as an album source (Match on Discogs, `!dg`, pasted Discogs links): label, catalogue number, format, styles and credits, strong for vinyl and rare releases. Sends the names you search for and the release IDs you pick to api.discogs.com. |
| `CODETTA_DISCOGS_TOKEN` | set in the app | Your personal Discogs token (discogs.com → Settings → Developers), which searching needs. Saved tokens live in `discogs.json` in the config folder, readable by Codetta only, and are never sent back to the browser. |
| `CODETTA_ACOUSTID` | chosen in the app | `on`/`off`: **Identify by sound** in the MusicBrainz match. Codetta fingerprints each track on your server with Chromaprint's `fpcalc` (included in the Docker image) and sends only that short code and the track length to [AcoustID](https://acoustid.org). Needs the MusicBrainz connection too. |
| `CODETTA_ACOUSTID_KEY` | Codetta's key | Use your own AcoustID application key instead of the one built into Codetta. |
| `CODETTA_ACOUSTID_USER_KEY` | connected in the app | Your AcoustID account's API key (acoustid.org → your account). From January 1, 2027 AcoustID needs one for every lookup. Easier: **Connect AcoustID** in Settings → Connections → AcoustID, where you approve Codetta on acoustid.org and nothing is copied. The key is kept in `acoustid.json` in the config folder, readable by Codetta only, and never sent back to the browser. |
| `CODETTA_FPCALC` | found on `PATH` | Path to `fpcalc`, if you run Codetta outside Docker (install it with `apt install libchromaprint-tools` or `brew install chromaprint`). |
| `CODETTA_FFMPEG` | found on `PATH` | Path to `ffmpeg`, used to measure loudness for ReplayGain, if you run Codetta outside Docker (`apt install ffmpeg`, `brew install ffmpeg`, `winget install ffmpeg`). |
| `CODETTA_SLSKD` | chosen in the app | `on`/`off`: **Soulseek through slskd**: search and download from Soulseek with your own [slskd](https://github.com/slskd/slskd). Searches go to your slskd, which asks other Soulseek users. Downloads must land in Codetta's inbox, so mount slskd's downloads folder at `/inbox`. |
| `CODETTA_SLSKD_URL` | set in the app | slskd's address as Codetta sees it, e.g. `http://slskd:5030` (same Docker network) or `http://192.168.1.50:5030`. Locks the field in the app. |
| `CODETTA_LIDARR` | chosen in the app | `on`/`off`: **Lidarr**: after Codetta changes files in Lidarr's folders, Lidarr rescans them straight away, and Codetta warns about Lidarr settings that would undo your fixes. See [Using Codetta with Lidarr](lidarr.md). |
| `CODETTA_LIDARR_URL` | set in the app | Lidarr's address as Codetta sees it, e.g. `http://lidarr:8686`. Locks the field in the app. |
| `CODETTA_MEDIA_SERVER` | chosen in the app | `on`/`off`: **Music server**: after Codetta changes files, your Navidrome (or other Subsonic server), Jellyfin, Emby, Plex or Lyrion gets a quick scan. See [Using Codetta with your music server](media-servers.md). |
| `CODETTA_MEDIA_SERVER_KIND` | set in the app | `subsonic`, `jellyfin`, `emby`, `plex` or `lyrion`. |
| `CODETTA_MEDIA_SERVER_URL` | set in the app | The server's address as Codetta sees it, e.g. `http://navidrome:4533`. |
| `CODETTA_MEDIA_SERVER_USER` / `CODETTA_MEDIA_SERVER_PASSWORD` | set in the app | Sign-in for Subsonic servers (Navidrome needs an admin user to start scans). |
| `CODETTA_MEDIA_SERVER_TOKEN` | set in the app | The Jellyfin/Emby API key or Plex token. Saved sign-ins live in `mediaserver.json` in the config folder, readable by Codetta only, and are never sent back to the browser. |
| `CODETTA_LIDARR_API_KEY` | set in the app | Lidarr's API key (Settings → General). Saved keys live in `lidarr.json` in the config folder, readable by Codetta only, and are never sent back to the browser. |
| `CODETTA_SLSKD_API_KEY` | set in the app | An API key from slskd's settings (`web → authentication → api_keys`, 16+ characters). Saved keys live in `slskd.json` in the config folder, readable by Codetta only, and are never sent back to the browser. |
| `CODETTA_AUDIOMUSE` | chosen in the app | `on`/`off`: **AudioMuse-AI** for Autoplay: songs that sound like the one playing, from your own [AudioMuse-AI](https://github.com/NeptuneHub/AudioMuse-AI) server. Sends the playing song's title and artist to it. See [Autoplay](autoplay.md). |
| `CODETTA_AUDIOMUSE_URL` | set in the app | AudioMuse-AI's address as Codetta sees it, e.g. `http://audiomuse-ai-flask-app:8000`. Locks the field in the app. |
| `CODETTA_AUDIOMUSE_TOKEN` | set in the app | The `API_TOKEN` set on AudioMuse-AI (only needed when its sign-in is on). Saved tokens live in `audiomuse.json` in the config folder, readable by Codetta only, and are never sent back to the browser. |
| `CODETTA_PUSH` | chosen in the app | `on`/`off`: **Phone notifications** through ntfy, Gotify or a webhook (set up in Settings → Notifications). Sends the title and text of the notifications you chose. |
| `CODETTA_LISTENBRAINZ` | chosen in the app | `on`/`off`: **ListenBrainz** for Autoplay: artists people listen to together. Sends the MusicBrainz IDs of the artists on the playing song to labs.api.listenbrainz.org. No account needed. |
| `CODETTA_LISTENBRAINZ_TOKEN` | set in the app | Your ListenBrainz user token, for scrobbling what you play (in Codetta and your music apps). Needs the ListenBrainz connection on. Saved tokens live in `listenbrainz.json` in the config folder, readable by Codetta only, and are never sent back to the browser. |
| `CODETTA_LISTENBRAINZ_URL` | set in the app | Scrobble to a ListenBrainz-API server of your own (like [Koito](https://github.com/gabehf/Koito)) instead of api.listenbrainz.org, e.g. `http://koito:8080`. The `/1` API path is added for you. Locks the server address in the app. Only scrobbling goes there: history import and Popular songs still ask ListenBrainz. |
| `CODETTA_LASTFM` | chosen in the app | `on`/`off`: **Last.fm** scrobbling. Sends what you play (title, artist, album and when) to ws.audioscrobbler.com, once a person has connected their Last.fm account. |
| `CODETTA_LASTFM_API_KEY`, `CODETTA_LASTFM_SECRET` | set in the app | The Last.fm API key and shared secret (last.fm/api/accounts), for scrobbling to Last.fm. Each person then connects their own account in Settings → Listening. Needs the Last.fm connection on (`CODETTA_LASTFM`). Saved keys live in `lastfm-app.json`, each person's session in `lastfm.json`, both readable by Codetta only and never sent back to the browser. |
| `CODETTA_WIKIPEDIA` | chosen in the app | `on`/`off`: **Wikipedia bios** at the top of an artist's folder and of a genre in Home. Artist bios need MusicBrainz on too: MusicBrainz names the artist's Wikidata item, and Codetta asks wikidata.org and wikipedia.org for that page. Genre bios match the genre against Wikidata's list of music genres (query.wikidata.org, once a month). |
| `CODETTA_APPLE_MOTION` | chosen in the app | `on`/`off`: **Apple Music animated covers** in the player and on album pages. Sends the album and artist names of albums you play or open to itunes.apple.com, then asks music.apple.com for that album's page and mvod.itunes.apple.com for its video, which is saved in `motion-covers` in the config folder and played from there. Needs ffmpeg (in the Docker image). |
| `CODETTA_LYRICS_LOOKUP` | chosen in the app | `on`/`off`: **Find lyrics** in the editor, and lyrics for a playing song that has none in its file. Each asks [lrclib.net](https://lrclib.net) for that one track (artist, title, album and length only). |
| `CODETTA_UPDATE_CHECK` | chosen in the app | `on`/`off`: twice a day, ask GitHub whether a newer release exists. Nothing about you or your library is sent. |

Choices made in the app are saved in `connections.json` in the config folder.

The provided compose file also runs the container with a read-only system
filesystem and without the ability to gain extra privileges.

## Multiple libraries

Keep music in more than one place (two drives, a FLAC collection and an MP3 one, a NAS share)? Mount
each one **inside** `/music`, and each becomes its own library:

```yaml
services:
  codetta:
    volumes:
      - /mnt/flac:/music/FLAC
      - /mnt/mp3:/music/MP3:ro
```

- **Each mount is a library.** A folder directly inside `/music` that's a separate mount (or a
  symbolic link) shows as its own library at the top of the Library, with its own artists and albums.
  Codetta never moves, renames or deletes the library folder itself.
- **`{library}` in Organize.** Organize keeps each song inside the library it's already in. With
  more than one library, patterns can also use `{library}` (the name of the song's library) to say
  where it goes in the path, e.g. `{library}/{albumartist}/{album}/…`. A pattern that starts with a
  library's name (`MP3/{albumartist}/…`) moves songs into that library.
- **A pattern per library.** Settings → Library → File and folder names gives each library a pattern
  of its own; empty uses the main pattern. Files inside a library use its pattern and stay there
  unless it names another library or uses `{library}`.
- **`:ro` mounts are never written to.** A library mounted read-only is only ever read: Organize,
  Auto-match, the Inbox and the file tools leave it alone and say why. It still plays, shows in Home
  and goes to music apps like any other.
- **Overlapping libraries show songs twice.** If two libraries hold the same music (the same albums
  in FLAC and in MP3, say), Codetta sees two copies, so those songs appear twice in Home, mixes and
  search. Mount only one of them, or keep the copies in libraries that don't overlap.

## Remote access and HTTPS

Codetta serves plain HTTP on port 8111. On your home network, or over
[Tailscale](https://tailscale.com/) (which already encrypts traffic between
your devices), that's fine.

**Don't expose Codetta directly to the internet.** If you want an `https://`
address:

- **Tailscale:** run `tailscale serve --bg 8111` on the server to get
  `https://<server>.<tailnet>.ts.net`, reachable only by your devices.
- **A reverse proxy** (Caddy, Traefik, nginx…): point it at port 8111. Codetta
  marks its session cookie `Secure` when the proxy sends
  `X-Forwarded-Proto: https`. A minimal Caddy example:

  ```
  codetta.example.com {
      reverse_proxy localhost:8111
  }
  ```
