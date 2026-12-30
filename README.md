<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/brand/logo-dark.svg">
    <img src="docs/brand/logo-light.svg" alt="Codetta" height="64">
  </picture>
</p>

<p align="center">
  <strong>Your music library, looked after. And played. On your own server.</strong><br>
  Fix tags, match albums on MusicBrainz, organize your files and bring in new music.<br>
  Then listen in your browser or any Subsonic app, with mixes made from how you listen.
</p>

<p align="center">
  <img alt="Status: beta" src="https://img.shields.io/badge/status-beta-3b82f6">
  <img alt="Version 0.25.6" src="https://img.shields.io/badge/version-0.25.6-0e7c74">
  <a href="LICENSE"><img alt="License: AGPL-3.0" src="https://img.shields.io/badge/license-AGPL--3.0-555"></a>
  <img alt="Python 3.14" src="https://img.shields.io/badge/python-3.14-3776ab">
  <a href="https://github.com/gavndev/codetta/actions/workflows/ci.yml"><img alt="Tests" src="https://github.com/gavndev/codetta/actions/workflows/ci.yml/badge.svg"></a>
  <a href="https://github.com/gavndev/codetta/pkgs/container/codetta"><img alt="Docker image on ghcr.io" src="https://img.shields.io/badge/docker-ghcr.io-2496ed"></a>
  <img alt="Plays in Subsonic apps" src="https://img.shields.io/badge/plays%20in-Subsonic%20apps-e8590c">
  <img alt="Works great with Navidrome" src="https://img.shields.io/badge/works%20with-Navidrome-6c5ce7">
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/media/hero-dark.gif">
    <img src="docs/media/hero-light.gif" alt="Codetta: your music library, looked after. And played. A wall of album covers and Codetta's own mixes: Morning Mix, Hip Hop Mix, Night Mix." width="900">
  </picture>
</p>

<p align="center">
  <a href="https://alternativeto.net/software/codetta/about/?utm_source=badge&utm_medium=referral"><img alt="Codetta | AlternativeTo" src="https://alternativeto.net/static/badges/badge-compact-color.svg"></a>
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#look-after-your-library">Features</a> ·
  <a href="#listen-to-it">Listen</a> ·
  <a href="#how-codetta-compares">Compare</a> ·
  <a href="#documentation">Docs</a> ·
  <a href="#whats-new">What's new</a>
</p>

---

If you run your own music server, you know the drill: a SoundCloud download
with no tags, an album where every track spells the artist differently, a
folder of loose files that shows up as *Unknown Album*. I made Codetta for home server users like me who want finer control over their
library. It's my hobby project, and I thought it could be useful to others too.

Codetta lives on your server, next to your music. **Open it on your laptop or
your phone, pick a track or a whole album, fix what's wrong and hit Save.**
Match albums on MusicBrainz for official tags and cover art, rename and
organize files into tidy folders, and let new music from your downloads folder
be matched and filed for you. Your files are updated **safely**, and anything
Codetta does can be **undone**.

**Then play it.** Codetta is a music server and a player too. Your albums get pages of their
own, with Hi-Res and Lossless badges, and **mixes build themselves from how you listen**: a
Morning Mix, On Repeat, Discovery, your favourite genres and artists, or mixes of your own making. Its own player has a
queue, lyrics that follow the song word by word, and **Autoplay** that keeps similar songs coming.
Symfonium, Feishin and other Subsonic apps play straight from Codetta as well, with your
favourites, playlists and mixes. Use it
next to [Navidrome](https://www.navidrome.org/), Jellyfin or Plex (they pick up every change
straight away), or on its own: everything stays on your server.

> [!NOTE]
> **Codetta is in beta.** The latest, 0.25, is about new music coming in: a lighter Inbox where each
> album says the one thing you need to know, and replacing an album with a better copy without losing
> its favourites and play counts. 0.24 syncs favourites with Navidrome both ways, and puts Codetta on
> your Homepage dashboard.
> Everything is in the [changelog](CHANGELOG.md). Codetta is careful with your files and used daily
> on real libraries, but keep a backup of your music, as you would with any tool that edits files.

> [!WARNING]
> **AcoustID is changing on January 1, 2027.** From then on, identifying music by sound needs your own
> free AcoustID account. Update to Codetta 0.15.4 or later and connect it once in Settings → Connections →
> AcoustID (you sign in at acoustid.org and approve Codetta, nothing to copy). Until you do, Identify by
> sound stops working and the inbox matches by tags alone. Everything else in Codetta is unaffected.

> **Codetta is AI-Assisted.** I understand the controversy surrounding AI usage in software. I prioritize transparency, hence the disclaimer for those who do not favor AI. This project is assisted by Claude Code.

## Quick start

On a server with [Docker](https://docs.docker.com/engine/install/):

```sh
mkdir codetta && cd codetta
curl -fsSLO https://raw.githubusercontent.com/gavndev/codetta/main/docker-compose.yml
cat > docker-compose.override.yml <<'EOF'
services:
  codetta:
    environment:
      PUID: "1000"   # the user that owns your music (ls -ln /path/to/music)
      PGID: "1000"
    volumes:
      - /path/to/your/music:/music
      # Optional: where new music lands (downloads, rips), for the inbox
      # - /path/to/downloads:/inbox
EOF
docker compose up -d
```

Open `http://<your-server>:8111` and create your account. A few short setup
steps follow (online features, folder naming, Auto-match, the inbox, optional
integrations). Each can be skipped and changed later.

Runs on Intel/AMD and ARM, from a Raspberry Pi 4 up: about a 40 MB download
and 70 MB of memory (about 130 MB at 100,000 tracks), and no disk activity when idle. The
[install guide](docs/install.md) walks through every step, including updates.

No server? Run it on your own computer instead: `pipx install codetta`
(or `sudo snap install codetta` on Ubuntu), then `codetta`
([details](docs/install.md#on-your-own-computer)).

## Look after your library

### Fix tags, one track or a whole album

Select tracks and change only what you need, or fill in one track and **Save to folder** to apply
exactly those changes to the whole album, cover art included. You see every change before anything
is written. Tag tools handle the tedious parts: tags from file names, paste a tracklist, fix garbled
text, change case, lyrics, ReplayGain.

<p align="center">
  <img src="docs/media/fix-an-album.webp" alt="Adding a genre and cover art on one track of Vespertine, then saving them to all twelve tracks in the folder" width="900">
</p>

### Match albums on MusicBrainz

Official titles, credits, dates, labels and cover art for any album folder, reviewed per file before
anything is written. Switch editions, set the edition you prefer, and match loose songs or untagged
files by sound. Discogs, Deezer and iTunes step in for albums MusicBrainz doesn't have.

<p align="center">
  <img src="docs/media/match.webp" alt="Matching Rumours on MusicBrainz: the releases found, the one picked, then Other editions to switch to a CD edition, with the changes listed per file" width="900">
</p>

### Organize, auto-match, keep it healthy

- **Organize** renames and moves files from their tags with a pattern like `{albumartist}/{album} ({year})/{disctrack} {title}`, with a preview first.
- **Auto-match** works through the music you already have in the background, album by album, and writes only confident matches.
- **Library health** finds albums your player shows split in two, missing tracks and covers, and real duplicates (and keeps the best copy), with one-tap fixes.

<p align="center">
  <img src="docs/media/tidy.webp" alt="Turning on Auto-match with tags, names and folders in Settings, previewing the new file names, then the Auto-match card on the Library page as it starts on the albums" width="900">
</p>

### Bring in new music

Point Codetta at your downloads folder. It groups what arrives into albums, matches each one (by tags,
or by sound) and files it with your folder pattern, on its own or after a quick review. You can also
import from your computer or phone.

<p align="center">
  <img src="docs/media/inbox.webp" alt="The inbox with four downloaded songs: three matched to their albums, one of them already in the library, one not found. Reviewing Hyperballad and writing its tags from Björk's Post" width="900">
</p>

### Search, and search beyond your library

Search the whole library by any tag (`genre: rap, hip-hop`, `artist: drake year: 2024`) and edit the
results like a folder. Start with a bang to search elsewhere from the same box: `!mb` MusicBrainz,
`!dg` Discogs, `!dz` Deezer, `!it` iTunes. Albums you already have are marked.

<p align="center">
  <img src="docs/media/bangs.webp" alt="Typing !mb in the search bar: the MusicBrainz chip, then artists and releases for Fleetwood Mac from MusicBrainz" width="900">
</p>

### Copy tags from one song to others

Right-click a song or a folder (long-press on a phone), **Copy tags…**, then **Paste** them onto
other songs: the quick fix for strays that split an album in two in your player.

<p align="center">
  <img src="docs/media/copy-paste.webp" alt="Copying the album, date and genre from Second Hand News, then pasting them onto two stray tracks tagged Rumours (2004 Remaster), with every change listed before saving" width="900">
</p>

## Listen to it

### Mixes that build themselves

From what you play and when, Codetta makes mixes: **Morning, Afternoon, Evening and Night**,
**On Repeat**, **Discovery**, **Essentials**, **New in Your Library**, **Forgotten Gems**, mixes of
your top **genres and artists** that change every Monday, and **Daily, Weekly, Monthly and Yearly
Mixes** if you switch them on. **Make a mix** of your own from decades, genres, artists and tempo.
Each has its own cover, in Codetta and in your music apps. They're worked out on your server, from
your own listening, and you choose which ones you get.

<p align="center">
  <img src="docs/media/mixes.webp" alt="The Mixes shelf in Home, with covers for Morning, Afternoon, Evening and Night Mix, On Repeat and Rediscover, then opening the Hip Hop Mix and pressing Play" width="900">
</p>

### Home, like a music app

**Home** opens with what you played last, then your favourites, most played, playlists,
genres, and every album with a page of its own: big cover, Play and Shuffle, a few lines about
the album, and a badge for each song (**Hi-Res**, **Lossless**, or the format and bitrate).
Long-press or right-click a song for **Play now**, which starts a radio from it. Import playlists
from other players or Spotify.

<p align="center">
  <img src="docs/media/album-page.webp" alt="Opening Blond from Recently played in Home: the album page with its Hi-Res and Lossless badges, then playing the album, with Up next in the panel on the right" width="900">
</p>

### A player of its own

Press play anywhere and Codetta plays it: on a desktop, a player bar along the bottom with **Up
next** and the **lyrics** beside your library; on a phone, a full-screen player coloured by the
cover. Synced lyrics follow the song **word by word**. When the queue runs out, **Autoplay** carries
on with songs that go with it: the same artists and the ones they feature, similar artists, the
same years and genres, and what you tend to play together. Albums can have **animated covers**,
from Apple Music or your own `cover.mp4`. Stop on one device and **pick up where you left off** on
another. [More →](docs/features.md#listen)

<p align="center">
  <img src="docs/media/player.webp" alt="Playing a song on a desktop: the player bar along the bottom, Up next and the lyrics following the song word by word in the panel on the right, then the big player with its lyrics" width="900">
</p>

### On your phone, and in your music apps

Add Codetta to your Home Screen and it opens like an app, on a home made for listening: what you
played last, your mixes, and Home, Library and Search along the bottom. Or switch on music apps, and
**Symfonium, Feishin, Narjo, Arpeggi, ARVIO** (on your TV) and other Subsonic apps play straight
from Codetta: covers, lyrics, favourites, playlists, mixes, offline downloads and similar-song
radio. [More →](docs/music-apps.md)

<p align="center">
  <img src="docs/media/phone-listening.webp" alt="Codetta on a phone, opened from the Home Screen: the listening home, the Morning Mix with its cover, then the full-screen player and what's up next" width="320">
</p>

### For everyone at home

Add the people you live with: each gets their own favourites, playlists, plays, mixes and
scrobbling, in the page and in their music apps. They can play everything and change nothing, or
you can let someone you trust **manage the library** too. Everyone can sign in with **single
sign-on** (Authentik, Authelia, Keycloak and others), and plays can go to **ListenBrainz** or
**Last.fm**. Moving from Navidrome? Each person brings their favourites, ratings, plays and
playlists along. [More →](docs/features.md#sharing-with-your-household)

## Built for your server

### Safe and private by design

- **Verified writes:** every save goes to a temporary copy that's checked before it replaces the original.
- **Undo anything** from Activity, across restarts. Deleted files wait 30 days in Recently deleted.
- **Backup and restore** from Settings: one file with your accounts, favourites, plays, playlists and settings.
- **Offline by default:** no tracking or telemetry; every online service is off until you turn it on, and says exactly what it sends. See [PRIVACY.md](PRIVACY.md) and [SECURITY.md](SECURITY.md).

### Fits your setup

- **Music servers:** keep Navidrome, Jellyfin, Emby, Plex or Lyrion if you like them: they read Codetta's tags and rescan straight after every change. [More →](docs/media-servers.md)
- **Lidarr:** rescans after Codetta's edits, and Codetta warns about settings that would undo them. [More →](docs/lidarr.md)
- **Autoplay:** songs that fit what just played: the same people, similar artists (ListenBrainz, Deezer), the same era and genres, with a lift from AudioMuse-AI. [More →](docs/autoplay.md)
- **Alexa:** play your library on an Echo ("Alexa, open home jukebox") with the free AskNavidrome skill. [How →](docs/alexa.md)
- **Your phone:** big touch targets, a full-screen editor and player, notifications through ntfy, Gotify or a webhook.
- **Optional:** Soulseek through your own slskd. [More →](docs/features.md#soulseek-through-slskd)

[**See every feature →**](docs/features.md#every-feature-at-a-glance)

## How Codetta compares

| | **Codetta** | [Picard](https://picard.musicbrainz.org/) | [beets](https://beets.io/) | [Metadata Remote](https://github.com/wow-signal-dev/metadata-remote) |
|---|---|---|---|---|
| What it is | Web app on your server | Desktop app | Command line | Web app on your server |
| Use it from your phone | ✅ Designed for it | ❌ | ❌ | ➖ Responsive |
| Match on MusicBrainz | ✅ Reviewed per file | ✅ | ✅ On import | ➖ Suggestions |
| Import a downloads folder | ✅ Inbox | ❌ | ✅ `beet import` | ❌ |
| Organize files | ✅ Preview, undo | ✅ | ✅ | ✅ Rename |
| Undo | ✅ Across restarts | ❌ | ❌ | ✅ Until restart |
| Stream to music apps | ✅ Subsonic apps | ❌ | ➖ MPD, via a plugin | ❌ |
| Mixes from your listening | ✅ | ❌ | ❌ | ❌ |
| License | AGPL-3.0 | GPL-2.0 | MIT | AGPL-3.0 |

[Full comparison →](docs/comparison.md)

## Documentation

**[Install & update](docs/install.md)** · **[Configuration](docs/configuration.md)** · **[Features](docs/features.md)** ·
**[FAQ](docs/faq.md)** · **[Architecture](ARCHITECTURE.md)** · **[Privacy](PRIVACY.md)** · **[Security](SECURITY.md)**

## What's new

Every change is in the [changelog](CHANGELOG.md) and on [GitHub Releases](https://github.com/gavndev/codetta/releases);
inside Codetta, **What's new** shows the notes for your version. Found a bug? [Open an issue](https://github.com/gavndev/codetta/issues).

## Contributing

Bug reports, ideas and pull requests are all welcome. [Open an issue](https://github.com/gavndev/codetta/issues)
(even a quick "this confused me" helps), or read [CONTRIBUTING.md](CONTRIBUTING.md) and
[ARCHITECTURE.md](ARCHITECTURE.md) before writing code. Testing new releases and improving the docs
help just as much. Forks are welcome too; please give yours a different name.

## Support

Codetta is free and open source, and it stays that way. If it's saved you some time and you'd like
to say thanks, there's a tip jar on [Ko-fi](https://ko-fi.com/gavndev). A star on GitHub or telling a
friend helps just as much.

## License

Codetta is free software under the [GNU AGPL v3.0](LICENSE) (or later): use it,
study it, change it and share it. If you run a modified version for others, you
must share your changes under the same license.

Codetta was created by Gavin Griggs.  
Copyright (C) 2026 Gavin Griggs and contributors.

## Thanks

To everyone who reported a bug, shaped a feature or sent a fix:

- [BernoldM](https://github.com/BernoldM): a detailed report on iTunes matching ([#3](https://github.com/gavndev/codetta/issues/3)) whose six suggestions all made it into Codetta
- [lalinsky](https://github.com/lalinsky), AcoustID's maintainer: the heads-up about AcoustID's user keys ([#6](https://github.com/gavndev/codetta/issues/6)) that led to connecting your own AcoustID account, before lookups need it in 2027
- [EddieFAF](https://github.com/EddieFAF): asked for release type, label and catalog number in folder names ([#8](https://github.com/gavndev/codetta/issues/8)), which got their own buttons in 0.15.5
- [ope_poe](https://www.reddit.com/user/ope_poe): asked whether Codetta works with Lyrion Music Server, which became the fifth music server it can tell to rescan, in 0.16.0
- [Thedevelop3r](https://github.com/Thedevelop3r) (Bilal Amjad): Codetta's first code contribution ([#9](https://github.com/gavndev/codetta/pull/9)), fixing a cover save that failed when tags were saved to the same song at the same moment, and a crash on odd cover links
- [jpjpjunior](https://github.com/jpjpjunior): speed ideas ([#25](https://github.com/gavndev/codetta/pull/25)) that made covers in music apps, Home and playlists lighter on the server, and fixes for more than one library in the music folder ([#26](https://github.com/gavndev/codetta/issues/26), [#27](https://github.com/gavndev/codetta/pull/27), [#28](https://github.com/gavndev/codetta/pull/28), [#29](https://github.com/gavndev/codetta/pull/29))
- [Music47ell](https://github.com/Music47ell) (Ahmet ALMAZ): found and fixed why tags couldn't be saved on some network and cloud mounts ([#57](https://github.com/gavndev/codetta/pull/57))

Found a bug or have an idea? [Open an issue](https://github.com/gavndev/codetta/issues) and you could be next on this list.

Codetta stands on [mutagen](https://github.com/quodlibet/mutagen), [FastAPI](https://fastapi.tiangolo.com/),
the [Schibsted Grotesk](https://github.com/schibsted/schibsted-grotesk) typeface and
[MusicBrainz Picard](https://picard.musicbrainz.org/docs/mappings/)'s tag mappings.

Made by [Gavin Griggs](https://gavingriggs.me).

<sub>The header, screenshots and clips show real releases for illustration: the covers belong to their artists and labels, and the audio files are silent stand-ins.</sub>
