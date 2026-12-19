[← Back to the README](../README.md)

# FAQ

**Does it work with Jellyfin, Plex or other players?**
Yes. Codetta writes standard tags, stored the way MusicBrainz Picard stores
them, so Navidrome, Jellyfin, Emby, Plex, Lyrion and any Subsonic server read them.
It's tuned for Navidrome's extra fields, but nothing about it is
Navidrome-only. Turn on the **Music server** connection and your server
rescans after every change. See [Using Codetta with your music server](media-servers.md).

**Does it rename or move my files?**
Only when you ask. Editing changes tags and embedded covers, nothing else.
**Organize** and the **inbox** do rename and move files, but you see every
move first, nothing is ever overwritten, and Activity can undo it.

**Do I need slskd for Soulseek?**
Yes. Codetta doesn't speak the Soulseek protocol itself; it asks your own
[slskd](https://github.com/slskd/slskd) to search and download, over slskd's
API. Mount slskd's downloads folder into Codetta at `/inbox` so the downloads
arrive in the inbox, and share a folder in slskd: many Soulseek users won't
send files to someone who shares nothing.

**Is downloading from Soulseek OK?**
That's up to you and where you live. Soulseek is a peer-to-peer network, and
what you download (and share) is your responsibility. Codetta only automates
what you'd otherwise do in slskd's own web page.

**How do I search for a tag that isn't in the list?**
Any tag name in your files works, e.g. `catalognumber: ABC-123`, or a custom
tag like `vibe: chill`. Separate several values with commas to match any of them.

**Does it need internet access?**
No. Codetta is fully offline unless you opt in. Everything, fonts included, is
served from your own server. After you create your account, Codetta asks
whether to stay offline or turn on online features ("connections"):
**Match on MusicBrainz** (with cover art), **Identify by sound** (AcoustID),
**Find lyrics** (LRCLIB) and the **update check**. Each one says exactly what it sends and where. Change them
any time in **Settings → Connections**, or lock them with environment variables;
`CODETTA_OFFLINE=on` blocks them all (see [Configuration](configuration.md)).

**How does Match on MusicBrainz work?**
Open an album folder and press **Match on MusicBrainz**. Codetta searches with
the album and artist already in your tags (or paste a release link from
musicbrainz.org) and lists the editions it finds, best fit first: year,
country, format, label and track count, with a match score. Pick one, and
Codetta pairs your files with its tracks by disc and track number, then by
title and length. You can change any pairing, choose which fields to write,
keep values you already have, and decide about cover art. Nothing is written
until you press **Write**, and the whole match can be undone from the activity
log. Tags are stored the way MusicBrainz Picard writes them, so Navidrome and
other players pick up the MusicBrainz IDs.

**Can it recognise untagged files by how they sound?**
Yes, with the **AcoustID** connection turned on (alongside MusicBrainz). In
**Match on MusicBrainz**, press **Listen**: Codetta makes a fingerprint of
each track on your server (a short code describing the sound, never the audio
itself) and asks AcoustID which recordings they are. Releases holding most of
your tracks come first, and each file is paired with its exact recording, so
wrong track numbers and missing titles don't matter. Tracks AcoustID doesn't
know are listed, and fall back to pairing by title and length. AcoustID is
free for non-commercial use. From January 1, 2027 it needs your own free
AcoustID account: press **Connect AcoustID** in Settings → Connections →
AcoustID, sign in at acoustid.org and approve Codetta.

**How do I add Codetta to my dashboard (Homepage, Homarr, Dashy…)?**
Codetta serves its icon in three versions, without needing sign-in, so any
dashboard can load it straight from your server:

| Icon | Use it on | Address |
|---|---|---|
| Full colour (teal square) | Any background | `http://your-server:8111/static/icons/codetta.png` |
| Light ("c." in white) | Dark dashboards | `http://your-server:8111/static/icons/codetta-light.png` |
| Dark ("c." in ink) | Light dashboards | `http://your-server:8111/static/icons/codetta-dark.png` |

Each also comes as `.svg` and `.webp`. They're in the repository under
`src/codetta/web/static/icons/` too. For example, in Homepage:

```yaml
- Codetta:
    icon: http://music-server:8111/static/icons/codetta.png
    href: http://music-server:8111
    description: Music tags
```

**Can several people use it?**
Yes. You can add people in your household (listeners or library managers), each
with their own favourites, plays, playlists, play queue and music-app sign-in —
see [Sharing with your household](features.md#sharing-with-your-household).

**My music app doesn't show the change yet.**
Most servers only notice changes on their next library scan. Start a scan in
your music app, or wait for the scheduled one.

**What if something goes wrong during a save?**
The original file is only replaced after the edited copy has been checked, so
an interrupted save leaves the original as it was. You can also undo any
change from Activity.

## Known limitations

- Raw `.aac` files (AAC outside an `.m4a`) aren't supported: they have no proper place for tags.
- Custom tag names (beyond Codetta's field list) work in FLAC, Ogg, Opus, WavPack and WMA files, not in ID3 or MP4 formats.

**How big a library can it handle?**
It's tested on a made-up library of 105,000 tracks (2,000 artists, 10,000 albums,
plus one folder of 5,000 loose files) on a 6-core machine with 6 GB of memory:

| | |
|---|---|
| First read of the whole library | about 35 seconds (in the background; everything works meanwhile) |
| Opening a folder of 5,000 tracks | first rows in under a second |
| Searching all 105,000 tracks | 60 to 260 ms |
| Library health over 10,000 albums | about 4 seconds the first time; then instant, refreshed in the background |
| Changing a tag on 1,000 files at once | about 6 seconds (each one a safe write), one undo |
| Memory | about 130 MB |

Bigger libraries work the same way, a little slower. On a Raspberry Pi or a
hard drive, expect the first read and big edits to take a few times longer.

