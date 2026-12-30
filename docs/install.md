[← Back to the README](../README.md)

# Installing Codetta

You need a server with [Docker](https://docs.docker.com/engine/install/) and
Docker Compose, and your music in a folder on that server.

Codetta is light enough for starter hardware like a Raspberry Pi 4 and scales
to big libraries:

| | Typical |
|---|---|
| Download (image) | about 100 MB, for Intel/AMD and ARM |
| Memory | about 70 MB for a typical library; about 130 MB at 100,000 tracks (plus short-lived helpers while it first reads a big library) |
| Search index | about 2 KB per track (10 MB for 5,000 tracks) |
| When idle | no CPU and no disk activity, so your drives can sleep |

> **No server?** Codetta also runs on your own computer (Linux or macOS;
> Windows support is coming), straight from your Music folder. See
> [On your own computer](#on-your-own-computer) below.

## 1. Back up your library

If you don't have a backup of your music yet, make one now. Codetta is
careful, but a backup protects you from the one thing no software can:
editing the wrong album.

## 2. Find the user that owns your music

Codetta runs as a normal user (never root), so the files it edits keep their
owner and your other apps can still read them:

```sh
ls -ln /path/to/your/music | head -3   # 3rd and 4th columns: user and group ID
```

On most single-user servers that's `1000` and `1000`.

## 3. Get Codetta

Make a folder for Codetta and download its compose file:

```sh
mkdir codetta && cd codetta
curl -fsSLO https://raw.githubusercontent.com/gavndev/codetta/main/docker-compose.yml
```

## 4. Point it at your music

Create `docker-compose.override.yml` next to `docker-compose.yml`, with your
own path and IDs:

```yaml
services:
  codetta:
    environment:
      PUID: "1000"   # from step 2
      PGID: "1000"
    volumes:
      - /path/to/your/music:/music
```

Keeping your settings in this separate file means updates never overwrite them.

Have more than one library? See [More than one music folder](#more-than-one-music-folder).

## 5. Start it

```sh
docker compose up -d
```

Docker downloads the ready-made image (`ghcr.io/gavndev/codetta`), which
works on Intel/AMD and ARM servers. On a big library, the search index takes a
few minutes to build in the background; everything else works straight away.

## 6. Create your account

Open `http://<your-server>:8111` and choose a username and password (at least
8 characters). Do this right away. For safety, the setup screen only works
from your home network, Tailscale or the server itself.

## 7. Try it on one album first

Pick an album you know well, make a small change, and check it in your music
app after its next library scan. Happy? Then it's ready for the rest of your
library.

## On Unraid

Until Codetta is in Community Applications, add it from its template: on the **Docker** tab, open
**Template repositories** at the bottom, add `https://github.com/gavndev/codetta`, save, then
**Add Container** and pick **Codetta** from the template list. Check the **Music** path, apply,
and open the web UI. The defaults run it as `nobody:users` (PUID 99, PGID 100), Unraid's usual
owner for shares; settings go to `/mnt/user/appdata/codetta`.

## More than one music folder

Codetta has one music folder, and every library you have can live inside it. With Docker, mount
each library as a folder inside `/music`, one line each:

```yaml
services:
  codetta:
    volumes:
      - /path/to/library-one:/music/Library One
      - /mnt/second-drive/music:/music/Library Two
      - /mnt/nas/archive:/music/Archive:ro   # read-only: Codetta plays it, never changes it
```

They show up side by side in the Library, and everything else treats them as one library:
search, Home, Mixes, Stats, the Inbox and music apps. Each library's own folders are its artists,
with their pictures and bios, and folder-browsing music apps list those artists rather than the
libraries. Organize keeps every file inside the library it's in, and never removes a library's
own folder. To move albums between libraries on purpose, start the pattern with a library's name
(`Library Two/{albumartist}/…`), or use `{library}` for the library a file is in. Organize can
move an album from one to another even across drives: it copies, checks the copy, and only then
removes the original, and Undo moves it back. A name with spaces needs no quotes in this form.
Want different names in different libraries (soundtracks in one layout, albums in another)?
**Settings → Library → File and folder names** gives each library a pattern of its own.

**Settings → Library → Music folders** lists each library Codetta found this way, and says which
ones it can't write to. On a read-only one you can browse, search and play, and saving tags says
the folder is read-only instead of changing anything.

Not using Docker (pip, the snap, the desktop app)? Point Codetta at one folder and put a link to
each other library inside it (`ln -s /mnt/second-drive/music ~/Music/Library\ Two`). The snap can
only reach your home folder and, after `sudo snap connect codetta:removable-media`, `/media` and
`/mnt`.

## Updating

Your version is shown on the sign-in screen and in Settings → About. When a
new release is out, a dot appears on the person icon, and Settings → About
shows what's new and the commands to run:

```sh
cd codetta
docker compose pull
docker compose up -d
```

To stay on a specific version, change `latest` in `docker-compose.yml` to a
version number such as `0.1.0`. Codetta never updates itself. That would mean giving it control of Docker,
and with it the rest of your server. Your account, presets and Activity
live in `./codetta-config` and are kept across updates.

## On your own computer

Without Docker, Codetta runs as a normal program and opens in your browser.
You need [Python 3.14](https://www.python.org/downloads/) or newer and
[pipx](https://pipx.pypa.io/) (or [uv](https://docs.astral.sh/uv/)):

```sh
pipx install codetta
# or: uv tool install codetta
codetta
```

On Ubuntu and other Linux systems with snaps, no Python needed:

```sh
sudo snap install codetta
codetta
# music on an external drive (/media, /mnt)? allow it once:
sudo snap connect codetta:removable-media
```

The snap updates itself; its settings live in `~/snap/codetta/common/config`.

Either way, `codetta` opens `http://localhost:8111` with your Music folder. Other folders and options:

```sh
codetta ~/Music/FLAC          # another folder
codetta --host 0.0.0.0        # also reachable from your phone on the same Wi-Fi
codetta --port 8200 --no-browser
codetta set-password          # create the account, or reset its password
codetta sign-out-all          # sign out every browser
```

By default it only listens on your own computer. Your account, presets and
search index are kept in your user's app-data folder (`~/.config/codetta` on
Linux, `~/Library/Application Support/Codetta` on macOS, `%APPDATA%\Codetta`
on Windows), or wherever `--config` / `CODETTA_CONFIG_DIR` says. Every
[setting](configuration.md) works as an environment variable here too.

Update with `pipx upgrade codetta` (or `uv tool upgrade codetta`), remove
with `pipx uninstall codetta`; your library and settings stay where they are.

## Signing in

- Each browser stays signed in for 30 days.
- The person icon in the top bar lets you set a profile picture, change your
  password or sign out. Changing the password signs out your other devices.
- After 5 wrong passwords, that device has to wait before trying again
  (30 seconds, doubling each time, up to 15 minutes).

### Resetting your password

Forgot your password? Reset it from the server:

```sh
docker exec -it codetta codetta-admin set-password
```

You'll be asked for a new password, and every device is signed out. To sign
out every device without changing the password, use `codetta-admin sign-out-all`.

The same command helps if the account file (`auth.json` in the config folder)
is ever damaged, say by a power cut. Codetta then says so on the sign-in screen
instead of offering the first-run setup, so nobody else on your network can
claim it.

## Removing Codetta

```sh
cd codetta
docker compose down
docker image rm ghcr.io/gavndev/codetta
```

Your music is never deleted. Remove the `codetta-config` folder too if you
don't want to keep your account, presets and Activity.
