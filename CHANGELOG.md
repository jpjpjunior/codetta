# Changelog

All notable changes to Codetta. Versions follow [Semantic Versioning](https://semver.org/).

## 0.25.8 (2026-12-31)

- **Right-to-left fixes in Match.** The matching dialog's text, field differences and split Match button line up properly in Arabic. Thanks to [Music47ell](https://github.com/Music47ell) ([#79](https://github.com/gavndev/codetta/pull/79)).

## 0.25.7 (2026-12-31)

- **Organize uses your saved library patterns.** Preview a mixed selection with each library's own naming rules, or choose one custom pattern for that run. Disc prefixes also work when the disc count is in a separate tag, and track and disc numbers in old ID3 text tags work too. ([#77](https://github.com/gavndev/codetta/issues/77))
- **Standardize ID3 track and disc numbers.** Preview moving legacy number tags into the standard ID3 fields under Actions. Conflicting numbers stay as they are, and Activity can undo the change.
- **Better track suggestions.** On a multi-disc album kept in one folder, Track's suggestion counts each disc's songs separately, so disc 2 starts at 1 instead of at the disc 1 count.
- **Fixed:** a tag action run in one tab no longer overwrites a song that was edited in another tab while the preview was open, and a failed Organize preview resets its button instead of leaving “Moving…”.
- **Fixed:** `%tracknumber%` and `%discnumber%` placeholders in Organize patterns read the old ID3 `TRACKNUMBER` and `DISCNUMBER` tags too.
- **Fixed:** the album name in the player opens the album’s Home page, not its Library folder.
- **Settings:** choices with four or more options use a drop-down, while up to three stay side by side.
- **Right-to-left fixes.** Accounts, menus, settings, lists and the player line up properly in Arabic, and the layout stays inside the window. Thanks to [Music47ell](https://github.com/Music47ell) ([#78](https://github.com/gavndev/codetta/pull/78)).

## 0.25.6 (2026-12-29)

- **Arabic.** Codetta's page can now be read in Arabic, right to left, picked in **Settings → General → Language** or by following the browser's language.

- **Send scrobbles to your own ListenBrainz-API server.** Running a proxy like Koito? The ListenBrainz settings box now has a **Server address** (the owner sets it once for everyone), or set `CODETTA_LISTENBRAINZ_URL`. The `/1` API path is added for you. History import and Popular songs still ask ListenBrainz itself. ([#76](https://github.com/gavndev/codetta/issues/76))

- **A naming pattern for each library.** Settings → Library → File and folder names can give each mounted or linked library a pattern of its own (or leave it on the main one); Organize, Auto-match and the inbox use it for files inside that library. Asked for by xInsertx ([#77](https://github.com/gavndev/codetta/issues/77)).

- **Smarter album matching.** Files with a barcode, catalogue number or ISRC are looked up by it, editions of the release group are compared by date, disc count and track lengths, and the Inbox and Auto-match check close runner-ups by their tracklist fit. Matched albums (Deezer, iTunes and Discogs ones too) show as matched in Library health straight away, and Library health updates changed albums in the background instead of re-checking the whole library. Thanks to [jpjpjunior](https://github.com/jpjpjunior) ([#74](https://github.com/gavndev/codetta/pull/74)).

## 0.25.5 (2026-12-27)

- **Covers for your playlists.** Open a playlist and tap its cover to choose a photo or one of its songs' covers. If you save playlists as files, a picture with the same name beside one is used too, as Navidrome does: `Rock.jpeg` next to `Rock.m3u8`. Importing a playlist file brings the picture beside it. Your music apps show the same cover. (#72)

## 0.25.4 (2026-12-27)

- **Fix: tools on a big page stopped at 1,000 songs** without saying so. Fill a tag, Find & replace, Actions and the others under **More** now do every song on the page, or just the ones you ticked, and show how far they are. Run tagger scripts does your whole library at once too, where it used to refuse more than 5,000 songs. A big job is saved in groups of up to about 1,000 songs, each with its own Undo in Activity.

## 0.25.3 (2026-12-27)

- **Your libraries, one by one, in music apps.** With more than one library in your music folder, each is a music folder of its own in apps that can switch between them, and artists, albums, search, favourites and random songs all follow the one you pick. If you also have folders beside your libraries, “Music” is now just those, so pick “all” in the app to see everything. Thanks to [jpjpjunior](https://github.com/jpjpjunior) ([#42](https://github.com/gavndev/codetta/pull/42)).

- **Fix: two quick taps zoomed the page in** on a phone, in the installed app too. They're just two taps now. Pinching still zooms.

- **Hours for long music.** Albums, playlists and mixes over an hour say “1 hr 39 min” now, not “99 min”.

- **Fix: some mixes were shorter than the length you chose.** The Morning, Afternoon, Evening and Night mixes and Forgotten Gems had 40 songs when Settings said 50. They're as long as you ask now, whenever there's enough music for it.

- **Home and Stats open faster.** Home counted every play of the year each time it opened. On a library of 15,000 songs with 60,000 plays, Home is ready about seven times sooner and Stats takes less than half the time.

- **Fix: memory grew with every tag edit.** Codetta kept older copies of its list of your library around, tens of megabytes each on a big one. They're let go as soon as there's a new one.

- **Fix: a page you'd already opened could turn into an error** when the connection dropped for a moment. It stays on screen now.

- **Fix: mixes could be too short for a whole day** when you opened Home while Codetta was still reading your library, after an update for example. They're made again once it's done. A song you move to another folder also stays in today's mixes.

- **Fix: albums played in Codetta were missing from music apps' “most played” and “recently played”** when they had no MusicBrainz ID.

- **Fix: picking up where you left off** came back at the wrong place when a song was in the queue twice, or when a music app had saved more than 1,000 songs.

## 0.25.2 (2026-12-25)

- **Snow settles on the player.** With the holiday look and its snow on (the wreath at the bottom of Settings → About), a little snow gathers along the top of the player, and on "Resume playing from". It stops at a thin layer. Don't want it? **Shovel the player**, beside the snow's own switch.

- **Bonus songs stay with their album.** Songs that aren't on the MusicBrainz release you matched no longer show up as a second copy of the album when they're in the same folder.

- **Every window has the same background.** The page behind a window is lightly blurred everywhere; some windows blurred it and others only darkened it. Scrolling a long window stays as smooth as before.

## 0.25.1 (2026-12-24)

- **A lighter Inbox.** Each album is one short row that says the one thing you need to know, like "Ready to file" or "Better than yours: MP3 320 → FLAC", with one button. Tap the row for the match, your copy next to the new one, and its songs. The rest is behind ⋯, and the tabs appear once the Inbox holds six albums or more.

- **The Soulseek window works the same way.** One row and one button for each request, and it tells you by itself when the copy you have is better than the one that came.

- **Autoplay asks Deezer again** after it was too busy to answer, instead of going without its similar artists until a restart.

## 0.25.0 (2026-12-24)

Mostly your requests: a clearer Inbox, replacing an album with a better copy, and a Soulseek window that shows what it downloaded.

- **Genres for everything the Inbox files** ([#59](https://github.com/gavndev/codetta/issues/59)). Settings → Inbox → Add genres from MusicBrainz writes the community genres with each match, so albums can file themselves without a review just to tick that box. It's off by default. Thanks to [novanai](https://github.com/novanai) for the idea.

- **Tabs in the Inbox** ([#61](https://github.com/gavndev/codetta/issues/61)). Still arriving, Not sure, Ready, Problem and the rest each get a tab with how many albums are in it, so a full Inbox is easier to work through. On the Problem tab, one button tries them all again. Thanks to [jpfieber](https://github.com/jpfieber) for the idea.

- **Replace an album with a better copy** ([#62](https://github.com/gavndev/codetta/issues/62)). When you already have an album that lands in the Inbox, it says how the two compare, like "Better quality: MP3 320 → FLAC", or warns you when the new one is worse. Then you choose: replace it, or keep both. Favourites, play counts and playlists move to the new songs for everyone who listens, and the old copy is kept for 30 days. An album you have never files itself a second time. Thanks to [jpfieber](https://github.com/jpfieber) for the idea.

- **Fix: upgrading an album through Soulseek lost its favourites.** Hearts, play counts and playlist places went away with the old files. They now move to the new ones. Many of those lost this way before come back by themselves: songs you had played, or hearted in a music app.

- **Have a look at a Soulseek download** ([#64](https://github.com/gavndev/codetta/issues/64)). Before you import it, or let it replace an album, open **Have a look**: every song with its length, quality and size, how it compares with the copy you have, and any file that can't be read. Thanks to [jpfieber](https://github.com/jpfieber) for the report.

- **Organize uses the artist folder you have** ([#66](https://github.com/gavndev/codetta/issues/66)). An album by "CAN" now goes into your `Can` folder, instead of starting a second one that a Mac or a Windows share can't tell apart. It works for every folder in the pattern, and the preview shows the real one. Organizing a whole folder can still change how it's spelled. Thanks to [jpfieber](https://github.com/jpfieber) for the report.

- **Fix: one Soulseek request could hold up all the others** ([#65](https://github.com/gavndev/codetta/issues/65)). Picking another source at the wrong moment left a request that couldn't be cancelled ("Request failed (500)"), and no other search went on after it. A request already stuck like this lets go by itself. Thanks to [jpfieber](https://github.com/jpfieber) for the report.

- **Remove a Soulseek download you don't want** ([#65](https://github.com/gavndev/codetta/issues/65)). A download waiting for your review now has **Remove** as well, which takes it off the list. Its files stay in the Inbox. Thanks to [jay23606](https://github.com/jay23606) for building it ([#67](https://github.com/gavndev/codetta/pull/67)).

- **Long lists scroll smoothly.** Folders and song lists with hundreds or thousands of songs stuttered, on phones most of all, and took a moment to open. Both are much quicker now.

- **Fix: "View on MusicBrainz" could open Apple Music** ([#60](https://github.com/gavndev/codetta/issues/60)). When a match comes from iTunes, Deezer or Discogs, the link now says so, and so does the album in the Inbox. Thanks to [jpfieber](https://github.com/jpfieber) for the report.

- **Get info in Home's menus** ([#55](https://github.com/gavndev/codetta/issues/55)). A song's menu in Home and in Up next now has **Get info** too, which says where the file is.

- **Tags are tidied instead of refused.** An MP3 takes the date 2024-5-1 (as 2024-05-01) and an M4A takes track 01 (as 1). When a format really can't keep a value, Codetta says why in plain words, and on a computer the list of changes no longer covers the reason.

- **Fix: a mistyped server address could end in "Internal Server Error".** Navidrome, slskd, Lidarr, AudioMuse-AI and the other connections now all say what an address should look like.

- **Fix: damaged pictures.** A cover or profile picture that broke off halfway through its download is turned down, instead of being saved to your songs.

- **Smaller fixes.** A long greeting on Home ("Merry Christmas" and your name) no longer pushes the Stats button onto a row of its own, "Add filter" fits on small phones, the page for a missing folder is laid out properly again, Make a mix says so when "From" is later than "To", and about 140 more texts are in Spanish.

- **Fix: a music app could find an empty library right after Codetta started.** If it asked while Codetta was still reading your music, it was told there was none for a few seconds more.

## 0.24.4 (2026-12-24)

Codetta's numbers on your Homepage, and a fix for filing a big Inbox.

- **Codetta on your dashboard** ([#49](https://github.com/gavndev/codetta/issues/49)). Settings → Music apps → Dashboard gives you a finished setup to paste into [Homepage](https://gethomepage.dev): your songs and albums, what's waiting in the Inbox, what Library health would like you to check, and what you're playing. It has a key of its own that can only read those numbers. Any other dashboard that reads JSON can use it too.

- **Fix: one MusicBrainz error stopped "File all"** ([#58](https://github.com/gavndev/codetta/issues/58)). The other albums are now filed all the same, and one that couldn't be stays ready to try again, with the reason. Codetta also asks MusicBrainz again after such an error, and remembers what it looked up for a big inbox, so filing rarely has to ask twice. Thanks to [jpfieber](https://github.com/jpfieber) for the report.

## 0.24.3 (2026-12-23)

Fixes for filing, tagging and tidying up, and a Settings search that works on a phone.

- **Searching Settings works on a phone.** The search box stays in sight with the results right under it, the best match first. Small typos are fine, and Back returns to your results.

- **Fix: albums filed under the wrong artist** ([#56](https://github.com/gavndev/codetta/issues/56)). If your tagger or naming script uses `$set` inside `$if`, it was set even when the condition didn't match, so a list of folder names sent every album to the last one. Only the side that applies runs now, as in Picard. Albums already filed in the wrong place can be put back with Undo in Activity. Thanks to [jpfieber](https://github.com/jpfieber) for the report, scripts and all.

- **Fix: apostrophes in Picard scripts.** Two names like "Guns N' Roses" and "Sinéad O'Connor" in one script were read as a pair of quotes, and every line between them was skipped.

- **Fix: an album that couldn't be tagged was filed anyway.** It now stays in the Inbox, says why, and you can try again.

- **Fix: editing tags on some network and cloud mounts.** Saving failed where the drive can't handle a file's extended attributes, as with some rclone and FUSE mounts. They're now kept where the drive can and left out where it can't, when tagging and when moving files between drives. Thanks to [Music47ell](https://github.com/Music47ell) for [the fix](https://github.com/gavndev/codetta/pull/57).

- **Fix: an error after deleting an artist's last album.** Deleting or moving it took the artist's empty folder away too, while you were still in it. The folder now stays until you delete it.

## 0.24.2 (2026-12-23)

One new setting, for artists who are credited under more than one name.

- **Artist names your way** ([#52](https://github.com/gavndev/codetta/issues/52)). Releases can credit one artist as "Maître Gims", "Gims" and "GIMS", which split them over several folders. Settings → Library now lets a match write artists as the release credits them (as before), by their own MusicBrainz name, or in a language you pick (米津玄師 can be Kenshi Yonezu). It counts for albums you match from now on: match an album again to rename its artists. Thanks to [Eric-sson](https://github.com/Eric-sson) for asking, with good examples.

## 0.24.1 (2026-12-23)

Security fixes, mostly for a Codetta you share with other people, favourites sync for people with thousands of them, and a match window you can hurry along. Updating is a good idea if you've added anyone in Settings → People, or have restored a backup.

- **Fix: favourites sync works with thousands of favourites** ([#50](https://github.com/gavndev/codetta/issues/50)). With more than about 2,300 favourite songs, Navidrome's list was longer than Codetta read, and the sync stopped with "The server sent something that isn't JSON". Codetta now reads the whole list, and if an answer really does get cut off, it says so. Nothing was added or removed by the syncs that failed. Thanks to [jpfieber](https://github.com/jpfieber) for tracking it down to the line.

- **Don't wait for MusicBrainz.** Match starts with a search by name, and until it finished you couldn't do anything else. Now you can press Listen straight away to identify the songs by sound, paste a link or search for something else, and there's a Stop button. Codetta really stops, too: a slow search no longer holds up what you ask next.

- **Import whole folders from your phone.** Quick import and Import and match could only take a whole folder on a computer. Phones get **Choose a folder** too now: an album or a folder of albums, with the folders inside kept as they are. On an iPhone it needs iOS 18.4 or later.

- **Fix: a slow import could be matched half finished.** When one song took more than two minutes to upload, the Inbox could take the songs that had already arrived for the whole album. It now waits for the ones still on their way.

- **The privacy, security and FAQ pages say what Codetta does today.** A few features had outgrown them. The privacy page now lists every connection you can switch on and what it sends.

- **Security: listeners could look into the Inbox and Recently deleted.** Listeners only get to see your library, but a specially written address, a saved queue or a music app could show them names, tags and songs waiting in the Inbox or in Recently deleted. They couldn't change anything there. Every way in is closed now.

- **Security: guessing someone else's password is slowed down again.** Someone with an account of their own could sign in as themselves between guesses, and so never be told to wait. Wrong passwords now count against the name that was tried.

- **Security: a restored backup stays private.** Restoring a backup left your account and connection keys readable by other users of the same server. They're only readable by Codetta again, and files an earlier restore left open are closed when Codetta starts.

- **Security: first-run setup behind a reverse proxy.** Creating the first account is only allowed from your home network or Tailscale, but behind a proxy in Docker every visitor looked local. Codetta now also looks at the address the proxy passes on. Setting up a new server through its public address? Do it from home, or set `CODETTA_ALLOW_PUBLIC_SETUP=on`.

- **Fix: library managers couldn't change their own password.** Codetta said their current password was wrong. It works now.

## 0.24.0 (2026-12-22)

Your favourites kept the same in Navidrome and Codetta, and a page for everything Codetta changed.

- **Your favourites, the same in Navidrome and Codetta** ([#50](https://github.com/gavndev/codetta/issues/50)). Using both? Link your Navidrome account in Settings → Listening → Favourites in sync, and favourite songs, albums and artists follow each other both ways, whichever app you hearted them in. The first sync only adds, on both sides. After that, taking one away in either takes it away in the other. If a lot of them go at once, Codetta asks before it changes anything. Everyone in the household links their own account.

- **Activity has a page of its own.** Every change Codetta makes to your files, day by day, is now in the sidebar (on a phone, in the account menu and the Library's ⋯ menu): the cover, what happened, and where. Open one to see each value before and after and the files it touched. Every change that can be undone has its Undo right there. Filter by tags, covers, files, imports or problems, or search for a song, a tag or a value. The tag editor keeps its short list, with a way to the whole page.

## 0.23.5 (2026-12-22)

Sort your albums and songs, nearly every Picard script function, and playlists with a Play button.

- **Sort your albums and songs.** Home's Albums and Songs pages have a new chip beside the title: sort by artist, title, date added, release date or most played, either way round, as a grid or a list. Each page remembers its own, and playing from the list follows the order you see.
- **Play and Shuffle on a playlist's page**, first in its row of buttons, as albums have them.
- **Fix: Settings could say "Loading…" forever.** Opening Settings just as the server restarted (an update, say) could leave parts of it waiting for good, mostly on a phone. They now ask again by themselves after a few seconds, and offer Try again if that fails too.
- **Fix: tagger scripts with `$datetime` were turned down** ([#53](https://github.com/gavndev/codetta/issues/53)). Codetta now knows it, and nearly every other Picard function it was missing: 30 in all, among them `$dateformat`, `$year`, `$join`, `$slice`, `$sortmulti`, `$unique`, `$map`, `$foreach`, `$while`, `$ne`, `$eq_any` and `$max`, in tagger scripts, naming patterns and Fill a tag alike. The few that need what Codetta doesn't keep (`$performer`, `$countryname`, `$is_complete`, `$matchedtracks`) say so by name.

## 0.23.4 (2026-12-22)

What you play stays yours, and what you're playing shows on your dashboard.

- **Fix: a music app could see what other people on your Codetta are playing.** Apps that show "now playing" got everyone's songs, with their names, though what each person plays is meant to be theirs alone. Each person now sees only their own.
- **What's playing, on your dashboard.** Songs playing in Codetta's own player now count as "now playing" too, not only those in music apps, so [Homepage](https://gethomepage.dev)'s Navidrome widget, pointed at Codetta, shows both. When nothing plays it says so, instead of staying blank ([#49](https://github.com/gavndev/codetta/issues/49)).

## 0.23.3 (2026-12-22)

Your own artist pictures, found wherever you keep them.

- **Your own artist pictures are found in more places** ([#51](https://github.com/gavndev/codetta/discussions/51)). An `artist.jpg` only counted in a top-level folder with the artist's exact name; otherwise, with Deezer off, music apps like Symfonium showed an album cover instead. Codetta now also looks in the folder that holds the artist's albums, however deep it is and whatever it's called (`FLAC/Radiohead`, `R/Radiohead`, `Beatles, The`), and inside their album folders. No connection needed.

## 0.23.2 (2026-12-22)

Make and edit smart playlists right in Codetta, tagger scripts that change the tags too, big smart playlists kept whole, and a few fixes.

- **Make and edit smart playlists in Codetta** ([#47](https://github.com/gavndev/codetta/issues/47)). No more writing an .nsp file elsewhere first: Import → New smart playlist (or New in Settings → Listening → Smart playlists) opens an editor with a name and the rules, starting from an example, and it says how many songs they pick as you type, or what's wrong. Edit is on a smart playlist's page and in Settings, to change its rules or rename it. A smart playlist that's an .nsp file in your music folder gets Edit a copy, so a file Navidrome also reads is never rewritten.
- **Fix: tagger scripts named the folder but didn't change the tags** ([#48](https://github.com/gavndev/codetta/issues/48)). A script that, say, keeps only the first album artist put the song in a "1nonly" folder while the file still said "1nonly & SXMPRA", which is what Plex and other players read. Now, as in Picard, what your tagger scripts change is written to the songs: when they're matched (Match, the Inbox, Auto-match, shown in the review as the tagger scripts') and when they're organized (the preview says how many songs it retags). It's all one change in Activity, undone together.
- **Fix: big smart playlists stopped at 5,000 songs** ([#46](https://github.com/gavndev/codetta/issues/46)). A smart playlist without a limit of its own now keeps every song, as in Navidrome, and music apps get them all. Its page in Home shows the first 10,000 and says how many there are.
- **Fix: tapping outside a choice did one of the choices.** Closing "Import music" by tapping beside it opened the file picker (as if you'd picked Import and match), and the same happened with "Choose a folder or files" and the folder info sheet's Copy location. A tap outside, or Escape, now just closes them.
- **Fix: the editor's "Save to folder" button counted the wrong thing.** Its number was how many fields you'd changed, so one changed field read "Save to folder (1)", and then the confirm said it would save to twelve songs. The button now says how many songs it reaches, the same as the confirm: "Save to all 12".
- **Fix: a paused song could start again by itself.** After a dropped connection the player tries the song again a few seconds later; if you pressed pause meanwhile, that try played it anyway. It now stays paused, ready where it was.

## 0.23.1 (2026-12-20)

Picard's tagger scripts, Actions that run on every match, hearts and stars where you like them, and a handful of fixes.

- **Actions that run by themselves.** Settings → Library → After every match: tick an Action (Move “feat.” to the title, Clean up titles, Title Case…) and it runs every time an album is matched, by Match on MusicBrainz, the Inbox (Import and match too) and Auto-match. What it changes shows in the match's review, marked with the Action's name, and one Undo takes back the match and the Action together. Thanks to Eric-sson for asking (#31).
- **A–Z letters on Home's Albums and Genres** too, by the artist's sort name as the albums are ordered ("The Beatles" under B). Thanks to [jpjpjunior](https://github.com/jpjpjunior) ([#43](https://github.com/gavndev/codetta/pull/43)).
- **Faster long lists.** A library's Songs page, and other long lists, draw many times faster: hearts and rows were looked over again for every batch drawn. Thanks to [jpjpjunior](https://github.com/jpjpjunior) ([#44](https://github.com/gavndev/codetta/pull/44)).
- **Hearts, stars and badges where you like them.** Settings → Listening has a choice for each of the three marks in Home's song lists (the favourite heart, the popular star and the quality badge): beside the title, as before (Apple Music's way), or lined up on the right by the time, in the same place on every row. Mix them as you like. Thanks to [jpjpjunior](https://github.com/jpjpjunior) for the lined-up column ([#41](https://github.com/gavndev/codetta/pull/41)).
- **Picard's tagger scripts, as you have them** (#40). Paste them in Settings → Library → Tagger scripts and turn each on or off. The ones that are on run on each song before your naming pattern, as in Picard, so the `%_hidden%` values they set and what they keep with `$set_a`/`$get_a` (Picard's Persistent Variables plugin, `$set_s` too) work in your naming script. **Run tagger scripts** in a folder's ⋯ menu (or on selected songs) writes what they change into the files: you see every change first, and Activity can undo it. New functions for them: `$setmulti`, `$delete`, `$copy` and `$copymerge`. Thanks to jpfieber for asking.
- **Covers load faster, and never half-drawn.** The full player, an album's page in the Library and the Inbox asked for the cover exactly as it is inside the song, often 3,000 px and several MB (a 1.5 MB picture to fill a phone's screen), which a phone on mobile data drew from the top down as it arrived. They now get a copy made for the size they show it at (79 KB for that one), the full player shows the small cover it already has until the sharp one is whole, and the next song's cover is fetched with its sound. Tapping a cover still shows the original.
- **The full player's cover steps back when you pause**, and comes forward when you play, in the Home Screen app too (it only did in a browser).
- **Fix: album colours could hide the smaller text.** A cover whose colour sits in the middle (the grey-brown of a black and white cover) made a background where the album's title read but its artist, date and tags faded away. Such a colour is now taken lighter or deeper until all of it reads.
- **Fix: back went round in circles.** Open an album straight away (from a link, or Home's "Show in Library") and its back link took you to the artist, whose back link took you to the album again, forever. Going up now keeps going up: album, artist, Library.

## 0.23.0 (2026-12-20)

A big one: Navidrome's smart playlists, your Picard naming scripts, stars beside an album's popular songs, letters down the side of long lists, and songs that start sooner and never sit silent.

- **Quick import.** Drop music onto a folder in the Library and choose **Quick import into “GS1”** to put it right there, as it is (no matching, nothing moved), or **Import and match** for the inbox as before. Both are also in a folder's menu, and **Import music** is in your account sheet on every screen. Activity can undo either.

- **Add an animated album cover.** Tap an album's cover in the Library and, under it, "+ Add an animated album cover": **Choose a video** puts your own (MP4, MOV or WebM) in the album folder as cover.mp4, and **Find on Apple Music** looks for Apple's now, with your own video as the fallback. Activity can undo it.

- **The album's cover, suggested.** Open a song with no cover (one added later, say) and the editor puts in the cover the album's other songs share, the way it suggests their tags. It isn't written until you press Save; Revert says no thanks, and moving on just lets it go.

- **Refresh library.** A new button (in your account sheet, and in a folder's menu) looks at your music folder straight away, so songs added, moved or changed outside Codetta (a file manager, a sync) show up without waiting, and says what it found.
- **Fix: pasting tags onto a WAV or MP3 did nothing.** Tags copied from a FLAC can include ones a WAV or MP3 can't hold (like "encoder"), and one of those stopped the whole paste. Codetta now pastes the rest and says which it left out.
- **Smart playlists.** Navidrome's `.nsp` files work in Codetta: rules that pick the songs (loved, rated, played in the last month, a genre, a decade, a bitrate…), nested as deep as you like, with sorting and limits. Codetta reads the ones in your music folder, you can add your own in Settings → Listening → Smart playlists (or from Import on Your music's playlists), and moving from Navidrome brings yours along. They're worked out for whoever is listening, keep up as you play, and show on Home and in every music app.
- **Popular songs.** On an album's page in Home, a small star right of the heart marks the songs most people play, from ListenBrainz's public listening counts (Deezer's chart for songs without MusicBrainz IDs, when Deezer is on). It's a new connection, off until you turn it on (a setup step asks once): only the songs' MusicBrainz IDs are sent, once a month at most per album.
- **A–Z down the side of long lists.** In the Library, a list of 40 folders or more (your artists) gets letters down its right edge, like Apple Music: tap one, or slide along them, and the list jumps there, with a big letter showing where you are.
- **Songs start sooner.** A song with a big cover inside it (a FLAC or MP3 straight from a phone or a camera can carry 3 MB) used to make the player download the whole picture before the first note. The player now gets the song without it (it shows the cover from elsewhere anyway): on mobile data that's seconds sooner. Your files aren't touched.
- **Fix: a song could sit at 0:00 with its pause button showing.** When a download stops without an error (Wi-Fi to mobile data, a phone suspending the app), the player now notices, starts the song again where it was, and after three tries says so instead of waiting forever.
- **Fix: songs kept their old order after you renumbered them.** Change track or disc numbers and the list puts them in order straight away (1, 2, 3, not 1, 3, 2).
- **Rows that scroll sideways work with a mouse.** An album's tags, Home's shelves and similar artists can be dragged, or scrolled with the wheel, on a computer too.
- **Fix: an invisible heart next to every song in the Library**, there to be tapped by accident on a phone. Hearts beside songs are in Home now, where you listen; the player and album pages keep theirs.
- **Presets have one button.** The presets button at the top right is gone: a folder's **Presets** button writes one, and **Manage presets** inside it makes and edits them (also in Settings → Library). What you change there is in the list as soon as you're back.
- **Tidier on a phone.** The icons at the top sit together as one group, a little bigger. While you're selecting songs, only Select all and Done stay up top, so the row no longer runs off the screen. **Import music** and **Refresh library** in your account sheet lose their arrows, since they do something right there rather than open a page.
- **Fix: an album's label read "[no label]"**, which is how MusicBrainz says it has none. It's not shown any more.

- **Picard naming scripts, as you have them.** Paste your MusicBrainz Picard file-naming script into Organize and it works: `%tag%` with every value, `$set` and kept values, `\(` for a bracket, scripts laid out on many lines, Picard's file details (`%_bits_per_sample%`, `%_sample_rate%`, `%_bitrate%`, `%_extension%`…) and 27 more functions: `$gt`, `$lt`, `$add`, `$sub`, `$len`, `$in`, `$inmulti`, `$rsearch`, `$rreplace`, `$pad`, `$truncate` and the rest. `{totaldiscs}` and `{totaltracks}` are new too, so `[$if($gt({totaldiscs},1),Disc {disc}/)]` puts discs in folders only when an album has more than one. The pattern box grows to fit a long script. Every pattern you have names files exactly as before. Thanks to jpfieber, meltapple and Eric-sson for asking (#31, #39).

- **Read-only libraries stay as they are.** A library folder mounted inside your music folder can't be moved, renamed or deleted by accident, and one mounted read-only (`:ro`) is never written to: Organize, Auto-match, the Inbox and the file tools leave it alone and say why. Organize also offers `{library}` when you have more than one. Thanks to [jpjpjunior](https://github.com/jpjpjunior) ([#36](https://github.com/gavndev/codetta/pull/36)).
- **Faster with big libraries and music apps.** Fewer trips to the disk for covers and library folders, and music apps (Symfonium, Feishin and the rest) get compressed answers, quick replies to their quick questions, and one catalogue build even when they ask many things at once. Thanks to [jpjpjunior](https://github.com/jpjpjunior) ([#37](https://github.com/gavndev/codetta/pull/37), [#38](https://github.com/gavndev/codetta/pull/38)).

- **Fix: going back to a long list lost your place.** Open an artist far down a big library (past the first hundred or so), go back, and you landed somewhere near the top instead of where you were. You're now right back at that artist.

- **Picked up from another device: one small pill.** When Codetta picks up what was playing on another device (Narjo, your computer), a slim "Resume playing from Narjo" pill now waits above the tab bar, instead of a message and the whole player stacked on top of each other. Tap it and the player takes its place, playing.

- **Your settings, the same everywhere.** Theme, album colours, language, layout, autoplay and the rest of your choices are now kept with your account instead of in each browser, so Safari, Codetta on your Home Screen and your computer all match (an iPhone gives a Home Screen app storage of its own, so they used to differ). Each person in your household keeps their own. Where you left off on a device, like the volume, stays on that device.

- **Album colours.** Home's album pages can take their colours from the cover (Settings → General → Album colours): **Solid** fills the page with its main colour, **Gradient** blends a few of them, and **Fluid** lets them drift slowly (a little more battery; Reduce Motion keeps it still). Text and buttons turn white or dark by whichever reads better, a black-and-white cover is tinted with its one strong colour, and leaving the album gives you your own theme back. Off by default: Codetta looks as it always has until you pick one.

- **Bios in a card of their own.** An artist's Wikipedia bio, an album's description and a genre's text now sit in a card with an "About" label, a proper More button and where they're from, instead of grey text running into the page.
- **Room for the cover in the playing bar.** On a phone the cover sat against the bar's round end; it now sits inside it, with even space around.
- **Similar artists in one line.** On an artist's page they sit in a single row you scroll sideways, instead of filling several lines.

- **Every artist behind a collaboration.** Tapping the artist on an album, in Home or in the Library, lists everyone it names: "Jeezy & Metro Boomin" filed in a folder of their own offers that folder, and Jeezy and Metro Boomin on their own too (with their pictures), where you have them. Home's album pages couldn't be tapped there at all before. Home and the player keep the list simple (names and pictures), the Library also says where each one leads, and the player now shows the artist's picture beside their name.

## 0.22.2 (2026-12-19)

A fix for people who look after the music with you.

- **Fix: library managers couldn't use Fill a tag.** Someone you trust with the music (a library manager) got "not allowed" from Fill a tag, though Find & replace and the other tag tools worked for them. Now it does too.

## 0.22.1 (2026-12-19)

Same-named artists and albums stay apart, and guests move to the title, with thanks to Eric-sson.

- **Same names, separate folders.** Match on MusicBrainz now also writes its disambiguation: the album's ("Deluxe edition", stored where beets and Navidrome read it as the album version) and the album artist's ("UK band"). Organize can use them as `{albumversion}` and `{albumartistcomment}`, so two artists or albums with the same name no longer end up in one folder. Thanks to Eric-sson for asking (#31).
- **Move "feat." to the title.** A new action: "Song" by "Artist feat. Guest" becomes "Song (feat. Guest)" by "Artist", so the song files under its main artist. Songs whose title already names the guests are left alone (#31).

## 0.22.0 (2026-12-18)

Your names learn functions, and more than one library works properly, with thanks to c0utta and jpjpjunior.

- **Functions in your file and folder names.** Organize's patterns now take the functions people know from foobar2000 and Picard: `$swapprefix({albumartist})` gives "Beatles, The", `$left({date},4)` keeps only the year, `$if({compilation},Compilations,{albumartist})` puts compilations together, and `$initial(…)` makes A–Z folders. There are 21 in all, listed under **Functions** below the tag buttons; tap one to add an example. Every pattern you already have works exactly as before. Thanks to c0utta for asking (#30).
- **Fill a tag from the others.** A new tool next to Find & replace (foobar2000's "Format value from other fields"): pick a tag and write a pattern with the same tags and functions, like `albumartistsort` = `$swapprefix({albumartist})` for proper sort names, or `date` = `$left({date},4)` to keep only the year. **Ideas…** has a few ready. You see every change first, and Undo puts it all back.
- **More than one library, done right.** With libraries mounted or linked inside your music folder (`/music/Library One`, `/music/Library Two`), Organize now keeps each file inside its own library instead of moving it to the top of the music folder, and never removes a library's folder. `{library}` names the library a file is in, and a pattern that starts with a library's name still moves albums there on purpose. Each library's folders are its artists again, with their pictures, bios and headers, and the Library calls a folder of only libraries "Libraries". Music apps that browse by folder list the artists inside each library, and in Library health nothing in a read-only library (`:ro`) offers a one-tap fix: it's still listed, so you know. Thanks to [jpjpjunior](https://github.com/jpjpjunior) ([#26](https://github.com/gavndev/codetta/issues/26), [#27](https://github.com/gavndev/codetta/pull/27), [#28](https://github.com/gavndev/codetta/pull/28), [#29](https://github.com/gavndev/codetta/pull/29)).
- **The Inbox says why it's not sure.** An album waiting for a review now says what's wrong instead of only "not sure": "Only 9 of this album's 17 songs are here" for a download that stopped halfway, or "These 2 songs are on Juve the Great, but their own tags say The Greatest Hits" for a few songs from a compilation that were found on another album.

## 0.21.1 (2026-12-18)

Faster all round, with thanks to jpjpjunior.

- **Faster all round.** Opening folders and albums, Home, Stats, batch edits, covers in music apps and Docker restarts all do less work: the search index holds the locks for less time and looks covers up directly, a save no longer reads the file again afterwards (and copies it instantly on Btrfs and XFS), and a restart no longer rewrites the owner of every cached thumbnail. The search index rebuilds once after updating. Thanks to [jpjpjunior](https://github.com/jpjpjunior) ([#25](https://github.com/gavndev/codetta/pull/25)).

## 0.21.0 (2026-12-18)

Bring your stuff and keep it safe: moving from Navidrome, your Last.fm history, backup and restore, and Library health that keeps the best copy. Plus a sleep timer, and animated covers your way.

- **Animated covers, your way.** Settings → Listening → **Animated covers** now has choices: Off, Big covers (the player and album pages), Everywhere, and On hover on a computer or When scrolling stops on a phone. With the Apple Music connection on, Codetta finds them for your whole library in the background, so grids show them without opening each album first. See [Animated covers](docs/features.md#animated-covers).
- **Sleep timer.** The moon button in the player stops the music after 15, 30 or 45 minutes, an hour, or at the end of this song. The music fades out and pauses, and the queue waits for you in the morning. See [Listen](docs/features.md#listen).
- **A little lighter on your server.** Music apps scrolling through albums get covers they've seen before without Codetta opening a single song, Home sorts its Recently added and updated lists once per library change instead of on every visit, and a moved song is found in your playlists straight away. Thanks to [jpjpjunior](https://github.com/jpjpjunior) for the ideas.
- **Keep the best copy.** Library health already found the same song twice and the same album in two folders; now it can sort them out. **Keep the best copy** picks the one to keep (Hi-Res over lossless over lossy, then the more complete copy: more songs, matched on MusicBrainz, a cover), shows every copy with its quality so you can pick another, and moves the rest to Recently deleted. One Undo in Activity puts them back. See [Library health](docs/features.md#library-health).
- **Checks for your music server and apps.** Library health has a new kind of check: albums by Various Artists that aren't marked as a compilation (one tap marks them), and albums whose songs disagree on their album ReplayGain, so the volume jumps between songs. With Navidrome as your music server it also finds albums Navidrome shows as several, because their songs carry different MusicBrainz release IDs.
- **Backup and restore, in the app.** Settings → **Backup** downloads one file with everything that makes your Codetta yours: accounts, everyone's favourites, plays, playlists and mixes, connections, presets and settings (not your music). **Restore** checks a backup, then Codetta restarts by itself with it in place; what was there before is kept aside in the config folder's `backups`, not lost. See [Backup and restore](docs/features.md#backup-and-restore).
- **Moving from Navidrome.** Settings → Listening → **Moving from Navidrome** brings in what you had there: favourite songs, albums and artists, ratings, play counts, your playlists and every play it kept (newer versions of Navidrome keep one). Choose `navidrome.db` from Navidrome's data folder, pick which user is you, and it's in. Nothing you've done in Codetta is overruled (play counts add up), and **Take it out** removes exactly what came in. See [Moving from Navidrome](docs/features.md#moving-from-navidrome).
- **Bring in your Last.fm history.** Used Last.fm before Codetta? Connect your account in Settings → Listening, then **Bring in my history** in Stats reads your old scrobbles and keeps the ones it finds in your library, just like the ListenBrainz import. Stats, your mixes and your year all count them. A play you scrobbled to both, or one Codetta already counted, is never added twice, and **Take them out** removes them again.

## 0.20.0 (2026-12-16)

Mixes of your own making, Discovery and four new mixes, animated covers, and a bigger cover in the player on phones.

- **Something's waiting on Home, until January 31.** It's a preview; the full one arrives next December.
- **Stats reads every genre in a tag.** A genre tag holding several ("Rap, Hip-Hop, Trap") counted as one long genre in Stats; each one counts on its own now, as everywhere else in Codetta.
- **Make a mix.** Up to three mixes of your own: pick decades or exact years, genres, artists and a tempo (BPM), whether to lean on your favourites (**Standard**), use **Only favourites**, or leave them out for **No favourites**, how long it is (25 songs to all of them, or 1 to 5 hours) and how often new songs come in. The mix redraws beside your choices with how many songs match. It's the last card on the Mixes shelf; your mixes come first in Home and in your music apps, and **Edit** on a mix's page changes one.
- **Rediscover is now Discovery.** Same idea, a new name: songs you loved and haven't played in over three months, the longest forgotten first. Your music apps keep the same playlist, renamed, and if you'd switched it off it stays off.
- **New mixes: Daily, Weekly, Monthly and Yearly.** **Daily Mix** is a bit of everything you love; **Weekly**, **Monthly** and **Yearly Mix** are your most played last week, last month and this year. They start switched off, so your music apps don't fill up: switch them on in Settings → Listening → Mixes.
- **Choose how long mixes are.** Settings → Listening → Mixes → **Length of mixes**: 25 to 200 songs, or about 1, 2 or 3 hours.
- **Every mix says when it's updated.** Its description ends with "Updated daily.", "Updated weekly, on Mondays." and so on.
- **Morning is your morning, all year.** The time-of-day mixes now use your time zone, so plays from before the clocks changed land in the right hour (a summer lunchtime song was counted an hour early, in the morning). A time of day you rarely listen at now says so instead of claiming to know your habits. **Discovery** (once Rediscover) no longer counts a song you hearted today as long forgotten.
- **One genre, however it's spelled, everywhere.** "Hip-Hop", "Hip Hop" and "HipHop", "R&B" and "Rhythm & Blues", "Alt R&B" and "Alternative R&B" were one genre in Home already; now they are in the Genre Mixes, Autoplay and music apps too, so you no longer get a Genre Mix for each spelling.
- **More of the Spanish shows up.** About a hundred lines added since Last.fm scrobbling (Last.fm, signing in with SSO, the holiday look, saving covers as files, animated covers) were translated but never shown; they are now.
- **The cover grows into the sidebar.** On a desktop, the arrow on the player bar's cover (**Expand**) shows the playing song's cover big at the foot of the sidebar, right above its name, animated cover and all; **Collapse** puts it back in the bar. Codetta remembers which you like.
- **Album covers stand beside the album.** On an album's page the cover lines up with the top of the title and stays beside everything under it (genres, buttons, the bio), a little bigger on a desktop, instead of floating halfway down a tall column.
- **No blur under the clock on the Home Screen.** With Codetta added to an iPhone's Home Screen, the page scrolled up under the clock and battery, where iOS blurs whatever passes; that strip now stays in the page's colour.
- **A bigger cover in the player on phones.** When the browser's own bars take some of the screen (Brave, Safari with its toolbar), the player's spacing and buttons give way first, so the cover stays nearly the full width instead of shrinking to half of it.
- **You can see when Codetta is looking something up.** While an artist's bio and similar artists, an album's or a genre's Wikipedia text, or an album's animated cover are being found, a quiet line says so ("Looking for an animated cover…"); answers Codetta already has show straight away, without it. When Apple Music has no animated cover for an album, the line says that for a few seconds instead of just going away.
- **Animated covers.** Albums can have a moving cover, a short silent loop where the still cover is. Codetta asks once whether to turn on **Apple Music animated covers** (also in Settings → Connections); with it on, Codetta finds the album's animated cover on Apple Music the first time you play or open it, saves it on your server and plays it from there. Or put your own `cover.mp4` in an album's folder. The player and the top of an album's page always show them; **Settings → Listening → Animated covers everywhere** adds the player bar, grids and lists. Reduced motion keeps every cover still, and **⋯ → Remove animated cover** takes away one that's of the wrong album.
- **`CODETTA_WIKIPEDIA` now works.** It was in the docs but did nothing; it switches Wikipedia bios on or off and locks the switch in the app, like the other connections.
- **Up next and lyrics read better on big screens.** In the side panel, Autoplay's heading and its Codetta Mix button sit on one line, the button in line with the songs below. The first and last lines of plain lyrics no longer fade away at the panel's edges, and the queue's scrollbar no longer sits on the drag handles.

## 0.19.9 (2026-12-15)

A quick fix for long-press menus in Firefox on Android.

- **Long-press menus work in Firefox on Android, for real this time.** Firefox opens its own long-press menu at nearly the same moment as Codetta's, and sends no tap when your finger lifts. Between them, the menu closed under your next tap, or the tap on Rename or Delete was swallowed. Now the first menu to open is the only one, and your next tap always does what it lands on. Thanks again to AliRazaM.

## 0.19.8 (2026-12-14)

The player bar stays where it belongs, Soulseek requests stop getting stuck, and the wording clean-up is finished.

- **The player bar stays put on big screens** ([#21](https://github.com/gavndev/codetta/issues/21)). Selecting songs on the desktop layout lifted the player and left an empty gap under it, over the selection bar; it now stays at the bottom with the selection bar above it. Right-click menus and the ⋯ menus open over the player instead of behind it. On tablets, the selection bar no longer runs off the right edge of the screen (Edit was cut off).
- **Soulseek requests no longer get stuck on "Matching".** A download you edited in the inbox lost track of the request that brought it, so the request never heard that it was imported, and one removed from the inbox stayed there for good. Now it says Imported, or that it left the inbox (and can be removed), and old stuck ones sort themselves out.
- **One name for each thing, everywhere.** The editor, the Match on MusicBrainz window, the tools (cue sheets, tags from file names, tracklists, ReplayGain), the Inbox, Soulseek results, Library health and Activity now count songs, not tracks, and say cover, not album art. Presets are used and written ("Use preset", "Write to 6 songs"), like Actions. Every source that fills in your tags is a match too: Match on Deezer, iTunes and Discogs, and "Match album" when MusicBrainz is off. "Find" stays for looking only, like Find in slskd. The Spanish follows, and reads right in the plural.
- **People, tidied up.** Settings → People lists everyone in one card with their initial, when they were last active and their "Manages the library" switch, explained once at the top instead of under every person. Adding someone has a card of its own.
- **Unraid.** Codetta has an Unraid template: add `https://github.com/gavndev/codetta` under Docker → Template repositories, then pick Codetta from Add Container ([how](docs/install.md#on-unraid)).

## 0.19.7 (2026-12-14)

Library managers for the household, Codetta on Alexa, better search in music apps, and the first of the wording clean-up.

- **Play Codetta on Alexa.** A new guide, [Play Codetta on Alexa](docs/alexa.md), sets up the free AskNavidrome skill so your Echo plays your own library: "Alexa, open home jukebox", then "play the album ICEMAN by Drake". It covers the Amazon console, Tailscale Funnel and the pitfalls we hit, tested on a real Echo Dot. Thanks to PetPeeve214 for asking.
- **Library managers.** Someone you trust with the music (a partner, say) can now manage the library without sharing your account: switch on **Manages the library** for them in Settings → People. They keep their own favourites, history and Last.fm, and can fix tags and covers, match, organize, file the Inbox, delete and restore, and undo. Codetta's settings, connections and the list of people stay yours. With single sign-on, `CODETTA_OIDC_ADMIN_GROUP` now makes its members library managers on their own accounts instead of signing them all in as you; your own provider account still signs in as the owner when its username matches yours. Thanks to AliRazaM for asking.
- **One name for each thing, starting with the Library.** An album in the Library now counts songs, not tracks ("Songs · 6 songs"), the same as Home. Track is kept for a song's number on its album, and file for the thing on disk. The button that looks an album up is called **Match on MusicBrainz** everywhere ("Match" on phones), like the window it opens and Auto-match. "Apply preset" is now **Use preset**, Actions write with **Write**, and messages point to **Activity** rather than "the activity log". The Spanish follows.
- **Fixed:** searching in music apps put names in alphabetical order, so "Drake" listed *Birdman feat. Drake* first. The closest names come first now, which also lets the AskNavidrome Alexa skill play the album you asked for.
- **Fixed:** in Firefox on Android, a long-press menu (to rename or delete, say) could vanish as soon as you lifted your finger, and a long menu closed when you scrolled it to reach the bottom. Thanks to AliRazaM for the report.
- **Fixed:** opening Codetta straight onto an album could show "Find album details" instead of "Match on MusicBrainz" until you moved to another page.

## 0.19.6 (2026-12-13)

Sign in with your own provider, covers kept as files, Last.fm scrobbling, per-album control over what gets tracked, and a little something for the holidays.

- **Covers as files, and smaller songs.** Codetta now shows the cover.jpg, folder.jpg or front.jpg in an album's folder for songs with no cover inside them, everywhere: Library, Home, search, the player, Mixes and music apps. **Save covers as files** (in an album's ⋯ menu, now on the album's own page too) can also **take the covers out of the songs**, so each song is smaller to keep offline on a phone. It shows how much smaller first, only takes a cover out where the saved file is that same picture, and one Undo in Activity puts everything back. Thanks to S-cripts for asking.

- **Single sign-on.** Sign in with the account you already have on Authentik, Authelia, Keycloak, Pocket ID or any other OpenID Connect provider: set `CODETTA_OIDC_ISSUER`, `_CLIENT_ID` and `_CLIENT_SECRET`, and the sign-in screen shows **Sign in with …** under the password form. Someone signing in for the first time becomes a listener, a group can decide who gets in, and another who signs in as the owner. Passwords keep working, and music apps keep their app passwords. See [Single sign-on](docs/configuration.md#single-sign-on-openid-connect). Thanks to AliRazaM for asking.

- **Something for the holidays.** At the very bottom of Settings → About there's a little wreath. Click it for twinkling lights around the search bar, a wreath by the logo, candy-cane progress bars and a "Happy holidays!" in the footer, plus a "Let it snow" if you want falling snow. Everything works the same, it just looks merrier, and "Put it away" turns it all back off. Off unless you click it, and only in that browser.

- **Last.fm scrobbling.** What you play can now go to Last.fm too, next to ListenBrainz or instead of it. Add a Last.fm API key once in Settings → Listening, then connect your account by allowing Codetta on last.fm. Each person on your Codetta connects their own.
- **Scrobbling, album by album.** An album's ⋯ menu has **Scrobbling…**: switch whether its plays count in Codetta, go to ListenBrainz, and go to Last.fm, or turn on **Don't track this album** so it plays and turns up in search but leaves no trace: no play count, no scrobbles, not shown as playing in music apps. **Past plays** shows how many plays of the album you have, with a button to wipe them from your play counts, Stats, Mixes and Most played. It replaces the "Don't send to ListenBrainz" line on album pages.

- **Every shelf can be a list.** Recently played, Mixes, Genres, your favourite artists and albums, and a genre's albums now have the same grid/list switch as Albums and Songs: covers to swipe through, or a list to scan. Each shelf remembers its choice.

- **Back goes back.** The back link at the top (‹ on a phone) now returns to the page you came from, as you left it: an album opened from Favourites says "‹ Favourites" and goes there, not up to Albums. Opened from a link or bookmark, it still goes up a level, and the Library and Your music tabs start fresh. On a computer the full trail stays, with "‹ Favourites" before it when you came from somewhere the trail doesn't show.

- **A roomier player.** The cover now takes all the space the rest of the player leaves, so it's as big as the screen allows, and a wide cover uses the full width instead of shrinking to a square's. Shuffle and Autoplay moved onto the row with play, quieter (a soft circle when on, no more bright white button), and Lyrics and Up next sit alone underneath.

- **Fix: "How Autoplay picks" cut off on a phone.** With AudioMuse on there are four choices, and the last one ran off the edge. On a phone they now sit two by two.

## 0.19.5 (2026-12-11)

A fix for libraries mounted inside the music folder.

- **Fix: "Read-only library" with libraries mounted inside the music folder.** With only folders inside it mounted (`/music/audio`, `/music/library`...), the music folder itself was the image's own empty folder, owned by root. Codetta said the whole library was read-only although every library could be saved in, and couldn't make new top-level folders for Organize. The container now gives that empty folder to Codetta's user (never a folder you mounted), and the warning only shows when Codetta can't save anywhere. Thanks to zahidhanif for the report and Thedevelop3r for tracing it.

## 0.19.4 (2026-12-09)

More than one music folder, made official.

- **More than one music folder, officially:** every library you have can live inside the music folder, each mounted as a folder of its own (one line each in the compose file), and Codetta treats them as one: search, Home, Mixes, Stats and music apps see them all, and Organize moves albums between them even across drives, with Undo. **Settings → Library → Music folders** lists each library it found and says which ones are read-only. See [More than one music folder](docs/install.md#more-than-one-music-folder). Thanks to zahidhanif for asking.
- **A read-only folder says so:** saving tags in a folder Codetta can't write to now says the folder is read-only, named the way you see it, instead of a system error with the server's own path.

## 0.19.3 (2026-12-09)

Covers that aren't square keep their own shape everywhere.

- **Covers keep their shape everywhere:** a cover that isn't square (a long sleeve, a tall one with an obi) used to sit in its square spot over a blurred copy of itself. On shelves, in grids and in lists it's now shown at its own shape, as wide or as tall as the spot allows, with nothing added: the rest of the square is simply left empty, so titles still line up.

## 0.19.2 (2026-12-09)

Smart shuffle, a choice of how Autoplay picks, albums you can keep out of ListenBrainz, and Auto-match that wakes up for new music.

- **Keep an album out of ListenBrainz:** long-press or right-click an album in Home and choose **Don't send to ListenBrainz**, or use the line under the description on its page. Its plays still count in Codetta (Stats, Mixes, Most played); only the scrobble is skipped, from Codetta's player and from music apps alike. Handy for your own music, or anything you'd rather not show on your profile. Each person's choice is their own, and it survives tag edits and moves.
- **Fix: Auto-match sat at "Getting ready" after new music arrived.** Once a pass through the library finished, albums added later waited until Codetta restarted, with the progress stuck at something like "423 of 425 checked". Looking at its progress now wakes it to check the new ones.
- **Auto-match's window follows along:** while it works, the count, the bar and the album it's on update every couple of seconds, so you can watch it instead of reopening the window.
- **Why an album isn't in Home:** Home lists songs with a title and an artist. A Library album page that isn't in Home now says what's missing ("Not in Home: no artist tag") where **Show in Home** would be, instead of showing nothing.
- **Fix: wider windows sat against the left edge on phones.** Auto-match, Recently deleted and a few others were narrower than the screen and pushed to the left. They're full-width bottom sheets like the rest.
- **Fix: play after a pause could run silent on an iPhone.** Now and then, pressing play after a pause moved the clock with no sound: the phone had let go of the sound while nothing was playing. Codetta now sets the place again as the sound starts, and after a long pause (or when the app was put away while paused) loads the song again at its place, which can't come back silent. The lock screen is also told whether Codetta is playing or paused.
- **Smart shuffle:** the shuffle button now goes round three ways: off, shuffle, and **smart shuffle**, which plays your list in random order and weaves in songs that fit, one after every three of yours. The added songs are marked with a small spark in Up next and can be removed like any other; turning smart shuffle off takes out the ones that haven't played.
- **Choose how Autoplay picks:** **Codetta Mix** (the default: the artist, everyone featured, similar artists, era and genre together), **Same artist**, **Same genre**, or **AudioMuse** (only what your AudioMuse-AI server says sounds alike; offered while AudioMuse is connected). Same artist and Same genre never go online. Pick one in Settings → Listening, or from the Autoplay heading in Up next. Smart shuffle picks the same way. When a mode runs out (an artist with three songs), the mix carries on so the music doesn't stop.

## 0.19.1 (2026-12-09)

A lighter Codetta, the listening side under one name, and hearts where you'd reach for them.

- **Hearts where you listen:** in Home, every song shows its heart beside the title, favourite or not, and an album's page has a heart beside its name. The Library still keeps them out of the way until you point at a row.
- **"Your music" is now Home:** the listening side had two names, Home on its tab and in the sidebar and "Your music" everywhere else. It's Home throughout now: the page's title, **Show in Home** on a Library album, and **Menus in Home** in Settings. Nothing moved; only the name changed.
- **Songs are songs:** the player said "track" in some places and "song" in others. It's "song" wherever you're listening; "track" is kept for an album's numbering and "file" for the thing on disk. (More of the app follows in the next release.)
- **An empty file says it's empty:** a file that's 0 bytes (a copy or download that made the file and never filled it) was reported as "Not a recognised audio file", which sent you looking at the format. It now says the file is empty and didn't finish copying.
- **Lighter on memory:** on a big library Codetta held far more than it needed. Each song kept its own copy of every tag name and of values thousands of songs share (the artist, the genre, the year), and everything a music app might ask about every song was worked out up front, whether or not an app ever asked. Shared values are now kept once, and what music apps need is worked out when they ask. On a 20,000-song test library, Codetta now peaks at about a third less memory (roughly 340 MB, down from 500).
- **Quicker to the first page:** when Codetta opens, it now asks for the first page at the same time as its settings instead of after them, so there's one wait less before something is on screen.
- **Files are read once for the index, not three times:** reading a file's tags and its cover were separate passes over the file. They're one now: the first scan of a 20,000-song library went from 7.5 seconds to 5.6, and saves are a little quicker too.
- **Favourite a song from its menu:** long-press or right-click a song in Home, in Up next or under the search box, and **Add to favourites** is there (or **Remove from favourites** for one that already is). On a phone's album page, where a song only shows a heart once it's a favourite, this is how you add one.
- **Fix: the Match window's summary sat against the Organize switch.** The "Organize after writing" card has even space around it now.

## 0.19.0 (2026-12-08)

Codetta now plays your music as well as it looks after it: a new player, a listening app from your phone's Home Screen, a desktop layout with a sidebar, mixes, stats, and Autoplay that stays on topic. It also opens faster, and a long list of small things got fixed along the way.

- **A new player:** open the player (tap or click the playing bar) and it's in the colour of the song's cover: the cover big, the title and artist under it with the heart beside them, the line being sung under that, and three large controls with play in the middle. Between the two times you can see the file's format and bitrate. Shuffle, Autoplay, Lyrics and Up next are four buttons along the bottom. On a phone the player takes the whole screen, and **Lyrics** or **Up next** takes it over with a small cover on top; on a desktop they open beside the cover as a second column. A cover that isn't square keeps its own shape, and a tap on it shows the picture full size. Held sideways, a phone gets a compact layout with every control in view.
- **Codetta as a music app on your phone:** add Codetta to your Home Screen (on an iPhone, Share, then **Add to Home Screen**; on Android or a desktop browser, **Install**) and it opens as its own app, full screen, on a listening home: a greeting, four big buttons (Albums, Songs, Favourites, Most played), what you played last, then your mixes, albums and playlists. Along the bottom are **Home**, **Library** and **Search**; tapping Search brings the search bar out with the keyboard up, so it no longer takes a row of every page. Everything for looking after your library is still there under Library. You sign in once more the first time, since the installed app keeps its own sign-in. In a browser nothing changes, and Settings → General → **On a phone** lets you choose either layout.
- **A playing pill you can read** (phones): the song's name and artist get most of the pill, with a square cover, pause, next and ×. The heart is in the player, one tap away. Song titles in lists can run to two lines instead of being cut to a few letters, and a long artist name shrinks to fit.
- **Swipes in the player** (touch screens): pull the player down to close it, and it follows your finger. Swipe up on the playing pill to open it. Swipe left or right, on the pill or on the big cover, for the next or previous song.
- **A new layout on desktops:** on a wide screen Codetta has a **sidebar** on the left with every place by name (Home, Library, Albums, Songs, Genres, Favourites, Stats, Inbox) and your mixes and playlists under them, in place of the row of unlabelled icons. The **player** is a bar along the bottom: the song and its heart on the left, the controls in the middle, and the format, the volume and a button for the panel on the right. While something plays, **Up next and the lyrics** sit in a panel on the right; close it for the Library's full width, and it steps aside by itself when you open the tag editor. Phones and narrow windows keep the layout they had.
- **Pick up where you left off, on any device:** the player remembers what you were playing: the song, how far in, and the queue after it. Open Codetta on your phone after listening on your computer (or come back to the same tab tomorrow) and it's there, paused at the same spot. It's saved on your server, in the same place your music apps keep their queue, so a queue left in a music app can be picked up in Codetta too. Each person has their own. It isn't live remote control: a device catches up when you open or return to it.
- **Up next, by hand:** the queue in the player is yours to arrange. Drag a song by its grip to move it (or use the arrow keys on the grip). Long-press or right-click a waiting song for its menu: Play now, Play next, Remove from the queue, Add to a playlist or Favourites, Go to album, Song credits, Download and Edit tags. **Select** picks several at once.
- **Tap a song, and the album plays on in order:** tapping a song in an album or a list always plays the rest from there in its own order, with Autoplay taking over only once the list is finished. Shuffle is for the Shuffle button and the player's own switch; **Play now** in a song's menu plays that one song and lets Autoplay follow it.
- **No gap between songs (on a computer):** a few seconds into a song, the player loads the next one ahead and starts it as this one reaches its last moment. Nothing waits for the network between songs, and albums that run on from track to track (live sets, mixes, classical) stay in one piece. It's as tight as a browser allows, a few hundredths of a second, not exact to the sample. Phones and tablets change songs the way they always have: an iPhone won't start a second player with its screen locked, so the music would stop.
- **Music that keeps going when the connection doesn't:** a phone moving between Wi-Fi and mobile data, or a server restarting, used to end the listening: the player closed and the queue was gone. Now the song and your place in it are kept, Codetta tries again for about a minute, and carries on from where it was. If it still can't reach the server it waits, paused, for you to press play. A file the browser can't play is skipped instead of stopping everything.
- **Lyrics, word by word:** synced lyrics light up word by word as they're sung, large, in the player. Lyrics that time each word (enhanced LRC) are followed exactly; ordinary synced lyrics have their words spread across each line. A timed `.lrc` file beside a song now wins over plain lyrics in its tag. And when a playing song has no lyrics in its file, Codetta looks them up on LRCLIB by itself (only with LRCLIB switched on in Settings → Online features) and asks whether to **save them in the file**; nothing is written unless you say so.
- **Autoplay that stays on topic:** when the queue runs out, every song that could follow is now scored for how well it fits: the same artist and everyone featured on the track, similar artists from ListenBrainz and Deezer together, the same era, the same genres, and what you tend to play alongside it. Play Brandy & Ye and you get mid-2000s R&B and old Ye, not this year's releases. It plays one version of a song (not the sped-up or instrumental cut beside the original) and leaves out interludes and skits. Music apps that ask the server for similar songs get the same picks. It also uses ListenBrainz's similar-artists data again: the service it used to ask had stopped answering, so it was quietly skipped. See [Autoplay](docs/autoplay.md).
- **Mixes: playlists that build themselves.** Your music gets a Mixes shelf, made from how you listen: a **Morning, Afternoon, Evening and Night Mix**, **On Repeat**, **Rediscover**, **Essentials**, **New in Your Library**, **Forgotten Gems**, and mixes of your strongest **genres and artists**, which rotate every Monday. Recent weeks lead; older plays fill in behind them. Every mix has its own cover in one shared style, your music apps get them as playlists whose names never change, and each person gets their own. Switch each mix on or off in Settings → Listening.
- **Stats: your listening in numbers.** Your music gets a **Stats** page: plays, time listened, songs and your day streak for the last week, month, year or all time, next to the time before. Then plays over time, your **top artists, songs, albums and genres**, and **when you listen**, by hour and by day. If you used ListenBrainz before Codetta, **Bring in my history** reads your old listens and keeps the ones it finds in your library; nothing is sent, and you can take them back out. Each person sees only their own, and it's all worked out on your server.
- **Search as you type:** start typing and the search box shows the best matches in your library: a top result (type "lil baby" and it's Lil Baby himself, not a song two other artists happen to share words with), then artists, albums, songs, genres, and your playlists and mixes. Featured artists count, and it forgives accents, "&" for "and", "$" for "s", and a typo ("radiohed" still finds Radiohead). **Full searches come best match first** too. It only ever searches your own library.
- **Album pages in Your music, with audio quality badges:** an album in Your music opens its own page, like a music app: big cover, artist, year, songs and length, **Play** and **Shuffle**, and its songs in track order. Each song and the album get a badge: **Hi-Res**, **Lossless**, or the format and bitrate, like **MP3 320**; tap one for the exact specs. The page also shows a short description from Wikipedia (with the Wikipedia and MusicBrainz connections on), the **record label**, the full release date, and a row of tags to swipe through: genres, the kind of release, the edition, Explicit or Clean, how many discs. On a phone the page is laid out like a record sleeve: the cover and its details centred, **Play** and **Shuffle** side by side, then the songs as a plain tracklist of number, title and time, where a tap plays (Edit tags is in a song's long-press menu). **Show in Library** opens the album's folder for editing, and the Library's album pages have **Show in Your music** to come back. After updating, Codetta re-reads your library once in the background to learn each file's bit depth.
- **A genre is one genre, however it's spelled:** files tagged by different tools rarely agree, so Genres showed "Hip-Hop" and "Hip Hop", or "R&B" and "Rhythm & Blues", as separate genres. Spellings of the same genre are now shown as one, named the way most of your songs spell it, in Genres, Stats and search. Nothing is changed in your files by that; a genre's page says how else it's spelled, and **Rename** can write one spelling to all of them (or merge it into another genre, as before). Neighbours stay apart: Hip-Hop and Rap are still two genres.
- **Recently played, front and centre:** Your music opens with a **Recently played** shelf: the albums you last listened to, newest first. Switch it to **Songs** for a compact strip of the last songs instead, and **See all** opens your last 100. It fills from plays in Codetta and in your music apps.
- **Recently added means added:** in Your music, Albums and Songs used to jump to the top whenever you edited their tags. Codetta now remembers when each file arrived, and tag edits, moves and renames don't change it. Music apps get the same date. A **Recently added | Recently updated** switch shows either one.
- **A player's menu in Your music:** right-click or long-press a song in Your music and the menu is about listening: **Play now**, **Play next**, **Add to queue**, **Add to…** (favourites or a playlist), Go to album, **Song credits** (who performed, wrote, produced and mixed it, from its tags) and Download. Songs and albums in the matches under the search box have the same menus. The file tools are one tap away under **More…**, and the Library keeps its full menu. Prefer the old one everywhere? Settings → General → **Menus in Your music**.
- **A look with more depth:** buttons are raised and rounded, lit from above, and press in when you tap them; the main button on each page is solid. Cards and album covers sit above the page, and the bars and menus float as glass. It's light and shadow, not movement: nothing new animates, so pages stay as quick as before.
- **Opens faster, most of all on a phone:** every time Codetta opened, the browser asked the server about each of its fifty script and style files, just to hear that nothing had changed. The browser now keeps them until Codetta itself is updated: opening the app is about 20 requests instead of 70.
- **Faster pictures everywhere:** search results, song lists, the player bar and album grids load small copies of covers instead of the full picture. A 40-pixel thumbnail used to download the whole cover, often a megabyte or more; now it's a few kilobytes.
- **Hearts and moves that don't wait on the disk:** hearting a whole album, or organizing a few hundred files, saved each song's favourites and play counts to disk one at a time. They're saved together now: hearting 500 songs took 2.6 seconds and takes a hundredth of one. Saving your place in a long queue is lighter too.
- **Write and organize in one go:** the Match on MusicBrainz window has an **Organize after writing** switch: the tags are written, then the files are renamed and filed with your Organize pattern, and you land in their new folder. Each step has its own undo. Back now sits next to the Write button, so picking a different release isn't one slip away from closing the window. Suggested by foomex.
- **Tidy up is now called Auto-match:** "Tidy up" and "Organize" sounded like the same thing. Organize renames and files what you point it at; the other one matches your whole library on MusicBrainz by itself, so that's what it's called now. Nothing about how it works has changed, and searching Settings for "tidy up" still finds it. Suggested by foomex.
- **Copy and paste tags from the menu:** right-click a song or folder (long-press on a phone) for **Copy tags…**, then **Paste N tags…** on any other songs or folder. You pick which tags to copy, see what will change before pasting, and Activity can undo it.
- **Notification pop-ups are a moment, not a reminder:** a new notification pops out of the bell for five seconds, once, and then waits in the bell's list. Opening Codetta no longer pops old unread ones again. A kind you switched off for the bell never reaches your phone either.
- **Smaller changes:** the log in Advanced mode shows what your music apps ask for, to help explain why an app's feature isn't working. Settings → Library folds its 16 health-check switches under one line, a switch's whole row flips it, and update notes under About read properly. An empty library says which folder Codetta is looking in. Very long album names stop after three lines. More of Your music follows your language in Spanish, and counts ("3 songs") are in Spanish again. The Full Credits preset, a list of blank fields, is gone unless you'd changed it.
- **Fix: reviewing an album from the Inbox left you at home.** With a batch to get through you reopened the Inbox after every album. It now returns by itself, where you left it, whether you wrote the tags or backed out. Thanks to foomex for the report.
- **Fix: Settings loading forever when the server can't be reached.** A Settings section showed "Loading…" forever. It now says it can't reach the server, with a **Try again** button.
- **Fix: long presses selecting menu text on iPhone.** Holding a finger on a menu item or button selected its words instead of doing nothing.
- **Fix: nothing scrolls sideways on a phone.** Settings → About was wider than the screen, and the activity log's "Saved" message sat on top of the newest change. Every page and window was checked at phone widths.
- **Smaller fixes:** a details line could wrap to start with "·"; Library health said "All good" on an empty library; the switches in first-run setup were square; the language picker in Settings was cut short on phones; the long-press menu hid behind the playing bar on phones; and a menu opened from inside a window hid behind it.

## 0.18.4 (2026-12-08)
Scrolling a window no longer keeps the GPU flat out, and an idle Codetta tab rests.

- **Fix: scrolling a window kept the GPU flat out** (issue #15, Zen Browser on a Mac): windows like the Inbox and Library health were frosted glass over a blurred page, and a blur has to be worked out again for every frame that anything on top of it moves. In Firefox-based browsers that meant 100% GPU for as long as you scrolled. Windows are now solid, with the page behind them dimmed instead of blurred, which made scrolling about five times lighter in our Firefox tests. The player bar, menus and notifications keep their glass. Thanks to BernoldM for sticking with this one.
- **Nothing moves when nothing's happening:** two things kept the browser busy for as long as a page was open. The search bar's examples rolled past for ever (in Firefox that alone used a good part of a processor core), and the cover in the player bar turned like a record for the whole song. The examples now fade in one after another, once, then the bar rests; the cover stays still. An idle Codetta tab now asks next to nothing of your computer.

## 0.18.3 (2026-12-07)
A signpost: the Match on MusicBrainz window now points to Tidy up, for when there's a whole library to match.

- **Tidy up is easier to find:** matching albums one at a time is fine for a few, not for thousands. The Match on MusicBrainz window now has a line that takes you to Tidy up (Settings → Library), which works through the whole library by itself: it looks up every album and loose song, fixes the tags, and can rename and file them too. Thanks to foomex for showing it was too well hidden.

## 0.18.2 (2026-12-06)
Two fixes from issue reports: Apple Music finds albums by duos, and the Inbox no longer keeps the GPU busy in Firefox-based browsers.

- **Fix: the Inbox kept the GPU busy in Firefox-based browsers** (issue #15, Zen Browser on a Mac): with the Inbox open, the search bar's rolling examples kept changing behind it, and a "Still arriving" album's status pulsed forever. Firefox redraws the blur behind an open window for every change, so the GPU never rested. The examples now pause while any window is open, "Still arriving" no longer pulses, and "Looking up…" pulses a few times, then holds. Thanks to BernoldM for the report.
- **Fix: Apple Music search with two artists** (issue #16): searching for an album by a duo like "pisty & SARVIA" found nothing, because Apple doesn't know the pair as one artist. Codetta now also looks up each credited artist on their own, and ignores credits in a title, so "Abba Vater (feat. Sarvia)" matches "ABBA VATER". Thanks to BernoldM for the report.

## 0.18.1 (2026-12-06)
A quiet one: Codetta starts keeping a history of your plays, so the mixes coming in 0.19.0 know your listening habits from day one.

- **Codetta now keeps a history of your plays:** each song you play, in Codetta or a music app, is noted with when you played it and where (Codetta, Symfonium, Amperfy…). It stays private on your server, in each person's own listening file. Nothing changes on screen yet: this is the groundwork for mixes built from how you listen (like "what you play in the morning"), coming in 0.19.0, so they know your habits from the day they arrive. A play a music app sends twice counts once, and the history follows songs you move or rename in Codetta.

## 0.18.0 (2026-12-02)
Share Codetta with your household, notifications on your phone, covers picked straight from the folder, and Open in Harmony working on iPhones again.

- **Notifications on your phone:** Settings → Notifications → On your phone sends the notifications you choose (albums waiting in the inbox, Soulseek downloads, something that stopped working, new versions) to your phone through ntfy, Gotify or a webhook (Discord, Slack and Home Assistant work as they are). There's a Send a test button, tapping a notification opens Codetta, and if the service stops answering the bell tells you once.
- **Use the cover that's already in the folder:** when a song has no album art but its folder has a picture (cover.jpg, folder.png, front.jpg...), the editor shows it under the empty art square. One tap puts it on the song, or on every selected song, ready to save.
- **Share Codetta with your household:** add people in the new **Settings → People**. Each one signs in with their own name and password, browses and plays the whole library, and keeps their own favourites, playlists, play history and ListenBrainz, in Codetta and in music apps (each gets their own app password). They can't change, move or delete anything, and you never see what they play. Removing someone (after a warning) deletes their account and everything of theirs.
- **Fixed:** Open in Harmony on an iPhone said "Can't reach the Codetta server". The new tab now goes to Harmony with the album looked up, and if Codetta can't find a barcode or store link it opens Harmony empty, so you can paste one yourself.

## 0.17.0 (2026-11-30)
Notifications only when they matter, albums kept up to date with MusicBrainz, playlists as files and from Spotify, cue sheets split into tracks, and over thirty fixes from Bilal Amjad, several of them security fixes.

- **Notifications only when they matter:** the bell now speaks up only when something needs you or stopped working. Albums the inbox files by itself no longer notify you one by one (that's what you asked it to do). When a round of lookups ends, one notification says which albums are waiting: "“Rumours” is ready to file", or "Your inbox has 3 albums that need a look". Soulseek's messages are shorter and clearer too.
- **Told when something stops working:** if your music server or Lidarr stops answering, so your edits don't show up there, Codetta tells you once (after trying again two minutes later, in case it was only restarting), and not again until it has worked once more. The same goes for a ListenBrainz token that's no longer accepted. Your plays are kept in the meantime.
- **Choose your notifications:** a new **Settings → Notifications** section switches the inbox, Soulseek and "something stopped working" notifications on or off. New versions and important warnings always show.
- **Keep matched albums up to date:** MusicBrainz keeps getting better (a fixed title, a corrected date, new credits). **Check for updates** on a matched album (the chevron next to Find in MusicBrainz) shows only what changed there since Codetta tagged it, and updates it in one undoable step. Tags you changed by hand stay as they are unless you say otherwise. Library health now also lists **Updates on MusicBrainz**: Codetta checks matched albums about once a month, slowly, in the background (switch it off under Checks).
- **Playlists in every player:** switch on **Save playlists as files** in Settings → Listening, and each playlist is kept as an `.m3u8` file in your music folder, so Navidrome, Jellyfin, Plex and other players show it too. Codetta only ever touches the files it wrote.
- **Import playlists:** **Import** next to New playlist turns `.m3u`/`.m3u8` files in your library into playlists, or brings in your Spotify playlists and liked songs from Spotify's data export, matched with your library by artist and title. You see what was found before anything is made, and can copy the list of songs you don't have yet.
- **Split albums kept as one file:** a CD rip that's one long file with a `.cue` sheet now says so when you open it, with **Split into tracks**. Lossless rips become FLAC tracks cut at the exact sample (gapless, same bit depth); MP3 and AAC are cut without converting. Tracks are tagged from the cue sheet, the original goes to Recently deleted, and one Undo puts it all back. Library health lists these albums too.
- **ARVIO works with Codetta:** add Codetta as a **Subsonic** server in ARVIO's Music tab (on Android TV and Fire TV). Every call it makes is now tested.
- **Fix: a power cut right after saving could wipe the account**, on some disks (like ext4 with default settings), and reopen the first-run setup screen. The account and sign-ins files are now forced to disk before they replace the old ones, so a save either happens in full or not at all.
- **A damaged account file never reopens setup:** if `auth.json` is ever emptied or damaged, Codetta no longer shows the first-run setup screen (where anyone on your network could have claimed it). The sign-in screen says what happened and how to set a new password with `codetta-admin set-password`.
- **Fix: every other settings file is saved the same safe way now**, from connections and the Inbox to presets, the activity log and listens waiting for ListenBrainz. A save that fails (say, on a full disk) no longer leaves `.notifications-…`, `.onboarding-…` and similar leftovers in the config folder, and the album art kept for Undo can no longer be left empty by a power cut. The cover and artist-picture caches skip the disk sync, so browsing stays as fast as before.
- **Fix: two saves of the same song could run at once** after more than 5,000 files had been edited since Codetta started: tidying up the list of per-file locks could drop a lock another save was about to take. Locks now go away by themselves only when nothing uses them.
- **Fix: a move or an import could replace a file that appeared at the last moment**, on disks without hard links (exFAT, some network shares) and when moving between disks (the Inbox's downloads folder, say). Codetta now claims the new name before it moves anything there, so a move or import never replaces another file.
- **Fix: undoing an export of covers stopped half-way** when the copy of an old cover kept for Undo was missing, with an error and no record of the covers it had already put back. It now carries on with the others and says which one it couldn't restore.
- **Fix: a cover file put back by Undo (or Redo) could only be read by Codetta**, so Jellyfin, Plex or a file manager no longer saw it. It's readable by everyone again, like when Codetta first wrote it.
- **Fix: after a crash, the next change could vanish from Activity** (and with it its Undo) at the following restart: it was written onto the end of the line the crash cut short. It now starts on a line of its own.
- **Fix: the settings backup made before an upgrade copied the picture caches**: up to 200 MB of cover thumbnails and thousands of artist pictures, in each of the three backups kept, which made that first start slow on a Raspberry Pi. Backups now leave them out; they're made again when needed.
- **Fix: Save covers as files with Replace left the old cover behind** when the new one had a different type: replacing `cover.jpg` with a PNG cover wrote `cover.png` next to it, and players that look for `cover.jpg` first kept showing the old picture. The old file is now taken away too, and Undo puts it back.
- **Fix: a playlist change that failed half-way (on a full disk, say) could empty the playlist**, or rename it without its new songs. Each playlist change is now saved all at once or not at all.
- **Fix: putting back a deleted library folder called `inbox` sent it to the downloads folder** instead, when a separate inbox folder is set up. Files from the inbox folder are now kept in Recently deleted under `@inbox`, so each goes back exactly where it came from. (Downloads cleared before this version go back to a library folder called `inbox`.)
- **Fix: an album downloaded again after it was filed sat in the Inbox as "Filed"** and was never matched or filed, because it had the same folder name as the first time. It's now treated as a new album.
- **Security: a password guesser on IPv6 could get round the sign-in limit** by using a new address every few tries (each home or server has billions of them), on the Codetta sign-in and on music apps' Subsonic sign-in. Failed sign-ins from IPv6 now count per network (/64), as one household.
- **Security: the API keys for slskd, Lidarr, your music server and AudioMuse could be sent to another server.** If one of those addresses redirected elsewhere (a misconfigured proxy, a server that was taken over), Codetta followed it and sent the key again. It now follows a redirect only within the same server (or from http up to https), and says so in Settings otherwise. The Discogs token is likewise no longer sent on when Discogs redirects to another host.
- **Security: a picture link could be used to guess the music-app password without limit.** Opening a cover picture's link (which music apps are given, and some share, say in a "now playing" status) wiped the count of wrong passwords, so a guesser could try four, open the picture, and start again. Picture links no longer reset it.
- **Security: `CODETTA_ALLOWED_HOSTS` could be got round by the DNS-rebinding attack it's there to block.** The page doing it could add an `X-Forwarded-Host` header naming an allowed host, and get through to a fresh install's setup screen (or to everything, with sign-in turned off). That header now only counts when it comes through a reverse proxy.
- **Fix: changing only the case of a folder's name (`album` to `Album`) could leave files in a hidden-away `….codetta-rename` folder** if the second step failed, with nothing in Activity to say where they were. They're now listed in Activity, and Undo puts them back.
- **Fix: a pattern in Tags from file names could keep the server busy for hours.** Two tags with nothing between them (`{title}{skip}…`) made Codetta try every way of splitting each name; each extra tag multiplied the time, and the preview runs while you type. Such patterns are now refused with a note to put a space or a dash between the tags (a number then a tag, like `{track}{title}`, still works), and a pattern can hold at most 12 tags.
- **Fix: one song with an odd character in its tags could stop music apps listing an album, a search or the lyrics.** Old or badly made files sometimes hold control characters (a bell, a form feed) that XML doesn't allow at all, so apps reading Codetta's XML couldn't read any of that answer. They're now left out.
- **Fix: some error messages showed where files sit on the server's disk** (`/music/Artist/song.flac`), for a file that's missing or can't be read, instead of the name you see in Codetta (`Artist/song.flac`).
- **Fix: filing an album from the Inbox (or a Soulseek download) after reviewing its match wrote the tags a second time, with the default choices**, undoing what you'd picked in the review (fields left out, "only fill empty tags", a file left alone), and adding a second entry to Activity. It now files the album with the tags exactly as the review wrote them.
- **Fix: filing after a review failed for a Deezer, iTunes or Discogs match**, with "That isn't a MusicBrainz release", after the tags had already been written, so the album stayed in the Inbox.
- **Security: on Windows, a request could reach files outside the music folder on another drive.** A path like `D:/folder/song.flac` passed the checks and was joined into `D:folder\song.flac`: it could be played, have its lyrics read, or (with ReplayGain) have its tags written. Codetta for Windows now refuses any path with a `:` in it, which is never part of a real file name there.
- **Fix: putting files back from Recently deleted could move some without recording it**, and then fail with a server error, when the batch also held files from an inbox folder that's no longer set up. Each file that can't go back is now reported on its own, and the rest are logged in Activity (and can be undone) as usual.
- **Fix: Organize could rename files Lidarr names while Lidarr couldn't be reached.** A check that failed (Lidarr restarting, the network) made Codetta forget that Lidarr renames files, until the next hourly check. Codetta now goes by what Lidarr last said in the meantime.
- **Fix: removing an album from the Inbox also removed any album in a folder inside it**, which the Inbox listed separately. Only the album's own files (its disc folders, cover and so on) go to Recently deleted now.
- **Fix: one listen ListenBrainz refused could take up to a hundred others with it.** Listens kept while ListenBrainz was unreachable are sent later in batches; when it refused a batch over a single malformed listen, the whole batch was dropped. Such a batch is now sent again one listen at a time, so only the bad one is left out.
- **Fix: a Discogs token that Discogs stopped accepting broke matching.** Searching for a match, applying a cover and finding an album's other sources ended in a server error, and Deezer's and iTunes' results were lost with it. Discogs is now skipped like any source that's unavailable, and searching Discogs on its own still says the token was turned down.
- **Fix: after renaming a folder or undoing a move, its cover and lyrics files showed up in search as songs that couldn't be read.** Only music files are added to the search index now, as in a full scan.
- **Fix: a folder that couldn't be read for a moment during a library scan disappeared from search**, for example on a network share that dropped out or after a permission change. Its songs now stay in the index until a scan can look at the folder again; a folder that's really gone is still removed.
- **Fix: connecting a Subsonic server (Navidrome, Gonic and others) failed with a server error when it had no music folders**, or sent its folder list in an unusual shape. Codetta now connects and simply lists no libraries, or the one it was sent.
- **Fix: one edition preference Codetta didn't recognise in its saved settings stopped it from starting**, for example after going back to an earlier version. Such a value is now skipped. And a change to the edition preferences that's refused (say, a country code that isn't two letters) no longer applies the other preferences sent with it.
- **Fix: turning Soulseek off in Settings → Connections didn't stop downloads already under way.** Codetta kept asking slskd about them every few seconds, including right after it started. It now leaves slskd alone while Soulseek is off, and carries on where it left off when it's turned back on.
- **Fix: setting a new cover deleted every other picture in the file**: the back cover, booklet scans and artist photos, from a MusicBrainz match, the editor or Find covers alike. Undo only puts the cover back, so they were lost for good. A new cover now replaces only the old cover, in FLAC, MP3 (and the other ID3 formats) and Ogg files. Removing the cover still removes them all.
- **Fix: choosing another source (or the next one) for a Soulseek download that had just finished left it in the Inbox**, next to the one you chose, as a second copy of the album. What came from the source you moved away from is now set aside in Recently deleted, as it already was while a download was still running.
- **Fix: a Soulseek download could stay at “Couldn't find this online”** when the Inbox started looking it up while its files were still arriving. That lookup's answer was kept even after Codetta knew the download was complete. An answer that comes back after the album was handed over, or after more of its files arrived, is now dropped and the album is looked up again.
- **Fix: a Soulseek download could be given up on at once when slskd still listed an earlier failed try at the same files**, say from asking for the same album again. Codetta now goes by the newest transfer of each file.
- **Fix: taking a song out of a playlist could take out a different one** when a music app changed that playlist at the same moment. The songs to remove are now found in the playlist as it is when the change is saved.

## 0.16.1 (2026-11-29)

Rename or merge a genre, sort genres, and fixes, including Codetta's first outside contribution.

- **Rename or merge a genre:** **Rename** on a genre's page changes its name on every song that has it, in one go. As you type, it shows how many songs change, and if the new name is a genre you already have ("Hip-Hop" into "Hip Hop"), the two become one. Only that genre changes: a song's other genres stay as they are, and "Experimental Hip-Hop" is left alone. Activity can undo it.
- **Sort genres:** **Sort by** next to Genres (in Your music and on See all) sorts them by **Most songs** (still the default), **A to Z** or **Most played** (how often their songs were played), and the button beside it turns the order round: fewest songs, Z to A or least played first. The button shows the chosen sort's mark, and this browser remembers your choice.
- **Fix: menus on phones ran under the bottom pill:** a long menu, like an album's **⋯**, hid its last items behind Library · Your music · Inbox. Menus now stop above the pill and scroll.
- **Fix: a song's heart was small to tap on phones.** It now has a finger-sized target, without making rows taller.
- **Fix: a cover and tags saved to one song at the same moment** (say, from two devices) could fail with "Saving album art unexpectedly changed the tags". The cover now waits for the tags and keeps them. Undo also puts back the right value when the same tag is saved twice at once.
- **Fix: a music app's cover link with odd characters** in it got a server error instead of a plain "wrong link" answer.

## 0.16.0 (2026-11-29)

Genres, favourite albums and songs with a heart, Lyrion support, and a round of fixes.

- **Genres in Your music:** after Albums and Songs, Your music now has your genres, the ones with the most songs first, each on its own coloured tile with one of its album covers. Tap a genre for its albums and all its songs, ready to play, select or edit, or use **See all** for every genre. "Hip Hop" and "hip hop" count as one, and a song tagged with several genres shows up in each.
- **Genre bios:** with the Wikipedia connection on (now called **Wikipedia bios**), a genre's page starts with a short history of it from Wikipedia, in your language when there's a page in it, like an artist's page. Codetta matches the genre against Wikidata's list of music genres, so "Rock" is rock music and never the stone, and a genre it doesn't know has no bio. That list is one request a month and says nothing about your music.
- **Your own text for a genre:** **Write your own text for this genre**, under a genre's bio, lets you type or paste your own. It's shown instead of Wikipedia's, works for genres Wikipedia doesn't know, and stays on your server. **Switch back to Wikipedia** shows Wikipedia's text again without losing yours, and **Switch to your own text** brings it back.
- **Favourite albums and songs with a heart:** a small ♥ sits next to an album's title on its page, next to each song's title, and next to the song in the player. Tap it and it pops, with a quick **Favourited!** that shrinks back into the heart. Your music → **Favourites** now has your albums and your songs in sections of their own (and artists you've starred in a music app), and favouriting a whole album keeps it apart from favourite songs. They're the same favourites music apps connected to Codetta show.
- **Lyrion Music Server:** Settings → Music apps & server now works with Lyrion (formerly Logitech Media Server) too. After Codetta changes files, Lyrion rescans new and changed files, so your edits show up in Squeezebox players and apps straight away. No sign-in needed, unless Lyrion's password protection is on.
- **Fix: opening the Inbox while it files an album** could say it "couldn't read the inbox folder", when the album moved into your library while Codetta was looking. It now just leaves that album out.
- **Fix: odd requests get a clear answer instead of a server error:** a file or folder name longer than any disk allows now says it's too long, and a music app asking for a playlist with an impossibly large number hears there's no such playlist.
- **Fix: song lengths could show as "3:60":** a song 3 minutes 59.6 seconds long now shows 4:00, in the track list, the player and Get info. The Inbox's time left no longer says "1 h 60 min" either.
- **Fix: lyrics files from Windows tools:** a `.lrc` file saved with a byte-order mark, as UTF-16 or in the old Windows encoding now reads right, in the player and in music apps, instead of showing "Caf�".
- **Fix: removed songs came back when you toggled shuffle:** a song you took out of Up next, or Autoplay's picks after switching Autoplay off, reappeared when shuffle was switched on or off. They now stay out.
- **The AcoustID heads-up only shows when you use AcoustID:** with the AcoustID connection switched off, the 2027 change doesn't affect you, so the banner no longer appears.
- **Fix: lyrics were cut at every ";"** when a file held two lyrics tags (say, two languages): saving split them into pieces. Lyrics are now always saved whole.
- **Better date tips:** a date like `1999-00-00` or `2016-08-00` (an unknown month or day, which players read differently) now gets a one-tap fix to `1999` or `2016-08`, and `20160820` becomes `2016-08-20`.
- **Huge covers are shrunk instead of refused:** a JPEG or PNG over 20 MB, like a high-resolution scan, used to say "That image is too large". The editor now makes it a 3000 × 3000 JPEG, the way it already did for other picture types.
- **Fix: English "or" in Spanish searches:** a search like `genre: pop, rap` showed "pop or rap" under the heading in every language. It now shows the values as you typed them, and a genre called, say, "Pop" is never translated.
- **Clearer message for a tag name a file can't hold:** saving a tag called, say, `a=b` to a FLAC file said only "Invalid tag for a flac file:". It now names the tag.
- **Fix: the sign-in footer covered the text above it on phones:** with the keyboard open, GitHub · Made with ♥ · version sat on top of "Forgot your password?". It now always sits below the sign-in box.

## 0.15.5 (2026-11-28)

Release type, label and catalog number for file and folder names.

- **More tags for file and folder names:** the pattern has buttons for **Release type**, **Label** and **Catalog number**, and the hint says what was true all along: any tag works, like `{media}` or `{originalyear}`. Coming from Picard, `{albumtype}`, `{recordlabel}` and `{cataloguenumber}` work too. Thanks to EddieFAF for asking.

## 0.15.4 (2026-11-28)

Connect AcoustID works now (it did nothing in 0.15.3), and the AcoustID banner and setup step are tidier.

- **Connect AcoustID works:** pressing it did nothing, because AcoustID's real answer is shaped a little differently from its documentation. Codetta now reads both. It also takes you to acoustid.org in the same tab, and acoustid.org brings you back. Before, it opened a new tab, which on iPhone hid any error message behind it.
- **The AcoustID banner sits under the search bar on phones,** above where you are (‹ Library), instead of below it.
- **AcoustID setup step without the repeated text:** the step no longer says the same thing twice.

## 0.15.3 (2026-11-27)

**Heads-up: AcoustID is changing.** From January 1, 2027, identifying music by sound needs your own free AcoustID account. Update, then connect it once in Settings → Connections → AcoustID, or Identify by sound stops working then.

- **Connect your AcoustID account:** from January 1, 2027, AcoustID needs each person's own free account to identify music by sound. In Settings → Connections → AcoustID, press **Connect AcoustID**, sign in at acoustid.org (with MusicBrainz, Google or just an email address) and approve Codetta: nothing to copy, and Codetta picks it up by itself. You can paste a key from acoustid.org instead, or set `CODETTA_ACOUSTID_USER_KEY`. If you use Identify by sound, Codetta asks you once. Until you connect, Listen says so with a button to connect, and the inbox matches by tags alone. Thanks to AcoustID's maintainer for the heads-up.
- **A heads-up about AcoustID:** a yellow banner at the top of Codetta explains the change until you connect. Close it and it stays away until your next visit; **Don't remind me again** hides it for good in that browser.

## 0.15.2 (2026-11-25)

Albums and Songs in Your music, and section titles in folders.

- **Albums and Songs in Your music:** between your lists and your playlists, Your music now has every album and every song in your library, the newest first, with **See all** for the whole lot. Only properly tagged music shows up: an album needs an album title and an album artist (so leftover tracks and untagged folders stay out), and a song needs a title and an artist. Each has a grid, like a streaming app, and a list, handier for scanning and searching: the two buttons on the right of its title switch between them, and your choice is remembered. Tap an album to open it, or a song to play it.
- **Section titles in folders:** a folder's folders and tracks each get a title line, like **Albums** (in an artist's folder), **Artists** (on the Library page) or **Folders**, and **Tracks**, with how many. The grid and list buttons sit on the right of that line, in their own rounded squares, the chosen one lit in Codetta's colour and the other dimmed (the same in Your music).

## 0.15.1 (2026-11-25)

Tags from file names finds dates wherever they are in a name.

- **Tags from file names finds dates anywhere:** {year}, {track}, {month} and {day} now only match numbers, so a pattern like `{title} {year} {month} {day} {skip}` reads a demo named `microphone_verse_2018_4_17_16_45_3` as the title "microphone verse" and the date 2018-04-17, however many words come before the date. Before, names full of underscores and numbers often didn't fit at all. Codetta suggests that pattern by itself for dated files, and ticks **Underscores are spaces** for you when a folder's names use them that way.

## 0.15.0 (2026-11-25)

Your music, artist pages, albums like the one you're on, and covers at their own shape.

- **A simpler first-run setup:** "Which music server do you use?" and "Listen in your music apps?" asked much the same thing twice. They're now one step, **How do you listen to your music?**: in music apps with Codetta as the server, with your own Navidrome, Jellyfin, Emby or Plex, or just in Codetta for now. The opening "Offline, unless you say so" list now has only the connections that are simply on or off; ones that need an address, a login or a key (Soulseek, Lidarr, AudioMuse-AI, your music server) are set up, and switched on, in their own steps. If you've been through either old step, you won't be asked again.
- **Fixes from a full test of every feature:**
  - In Settings → Library health, a check's switch stayed greyed out after one change, and changing a second check could quietly switch the first back on.
  - Organize said "17 files will move. Nothing to move." at once, and its "Remember this pattern" box was ticked by default, so a one-off pattern became your default.
  - ReplayGain offered to write gains for silent tracks, then wrote nothing.
  - The inbox could say "Already in your library" about an album moved or deleted outside Codetta.
  - With the editor open, the selection bar ran under it.
  - Add to… put songs in a playlist in the order you ticked them, not the order they're listed.
  - Deleting a playlist briefly showed an error before going back to Your music.
  - The heart in the top bar now lights up on Your music.
  - A link to a folder that doesn't exist kept the old folder's path at the top.
  - Two setup screens still pointed to the old account menu.
- **Reorder playlists:** press **Reorder** in a playlist and drag songs by their grip, with the mouse or a finger (the list scrolls when you reach the edge; the arrow keys work too). The new order is saved straight away, and music apps see it as well.
- **Covers of every shape:** a Japanese CD with its obi, a cassette J-card, a long soundtrack sleeve. The album page now shows a cover at its own shape, and the folder grid, the player and the editor show the whole cover (over a soft blur of itself) instead of cropping it square.
- **Choose which cover when matching:** when the Cover Art Archive has more than one front for a release, such as with and without the obi, the MusicBrainz review shows them all under **Which cover** so you can pick the one written to your files.
- **Your music:** favourites, most played, recently played and your playlists, in the page (the heart in the top bar). They're the same ones your music apps see, so a song starred in Symfonium is a favourite here too. Select songs anywhere and use **Add to…** to add them to favourites or a playlist, or make a new one; rename, delete and take songs out of playlists right there.
- **A pill at the bottom of your phone:** Library, Your music and the inbox now sit in an iPhone-style bar at the bottom of the screen, so the top bar is no longer crowded. It steps aside while you select songs or edit.
- **Albums like this one:** under an album's songs, more by the same artist and albums you might also like, all from your library: by similar artists (with Deezer on) and in the same genre from around the same time. Scroll on, past a line, for albums you don't have yet: the artist's best-known ones you're missing, then similar albums, each with **Find in slskd**. Suggestions only appear for albums MusicBrainz (or Deezer, iTunes or Discogs) has identified, and the same goes for an artist's bio and similar artists: nothing is guessed from a name alone. A collaboration only gets albums by its artists together, never each one's own. The part below the line needs the Deezer connection, and it leaves out what you already have (even under a slightly different title), extra editions and best-ofs.
- **Artist pages:** an artist's folder now opens with their picture, a short bio and similar artists, a little like Last.fm. Similar artists you have come first and open their folder. The bio is from Wikipedia, in your language when there's a page in it: turn on the new **Wikipedia artist bios** connection (it works with MusicBrainz, which points to the right page). Similar artists come from Deezer. A folder named after several artists ("Ali Sethi & Nicolas Jaar") shows each of their pictures together instead, and tapping one goes to that artist. A duo or band with one name of its own ("Simon & Garfunkel") stays one artist.
- **Open in Harmony:** for albums MusicBrainz doesn't have yet, the Find in MusicBrainz drop-down opens [Harmony](https://harmony.pulsewidth.org.uk/) with the album already looked up, by its barcode or its Deezer or iTunes page, ready to add to MusicBrainz.
- **Fix: you can type in the Soulseek search box while a search runs.** The window refreshes itself every couple of seconds while it works, and that used to empty the box (and close any open file list). Both now stay as they are. While a search waits for you to pick a source, the window no longer refreshes at all, and otherwise it only redraws when something has actually changed.
- **Soulseek, more like slskd's own:** **View all files in the folder** shows every file a source has in that folder (a search only lists the ones that matched your words), tick boxes choose which tracks to download (the button says "Download 3 of 12"), and **Load more sources** shows the rest of what the search found instead of the first 8.
- **Album art, full size:** tap or click the cover at the top of an album, or in the tag editor, to see it at full quality and its own shape, as big as your screen allows, with its size underneath. X, Escape or a tap outside closes it. The tag editor's art now keeps the cover's real shape too (a 3400 × 3000 cover is a little wider than tall, not cropped square); **Replace**, or dropping an image on it, still changes it.
- **A tidier right-click (long-press) menu:** its items are now in groups (moving and renaming, tag tools, finding online, info and download, delete), and on a phone it always stays above the tab bar. On a search result it starts with **Go to album**, which closes the search, opens the album the track is in and points the track out.
- **Buttons show they're working:** in the Inbox and the Soulseek window, a button that waits on the server (or on slskd), such as File, Use this match, Skip, Remove, Download or Check again, now shows a small spinner until it's done and ignores a second tap. On iPhone, buttons also look pressed when you tap them.
- **Fix: some windows couldn't be closed.** Save covers as files, Paste a tracklist, Tags from file names and ReplayGain ignored their X and Cancel buttons (only Escape worked). Every window now closes from its buttons or a click outside it.
- **Settings sits in the middle of big screens:** on a wide or ultrawide monitor, Settings opens as a centred window instead of stretching from edge to edge.
- **Tidier Settings:** each online service's switch now sits right above its own settings, and they're grouped by what they're for. ListenBrainz and AudioMuse-AI are under Listening, your music server (Navidrome, Jellyfin, Emby, Plex) is next to the music apps in **Music apps & server**, and Connections is split into tags, covers and lyrics; getting music; and Codetta itself.
- **Match album tags:** select the tracks that won't group with their album (a bonus track, a physical-only song) and press **Match album…**. They get the same album tags as the rest of the album, from what the folder's other tracks share or from one track you pick, while their own title, artist, numbers, lyrics and IDs stay. You see every change first, and Activity can undo it.
- **Compare tags:** select 2 to 4 tracks and press **Compare** to see their tags side by side. Codetta points out the album tags that differ, the ones that make players split an album.
- **Copy and paste in the selection bar:** Copy lets you pick which tags to copy (album tags are ticked for you), and Paste puts them on the tracks you select next. Every button in the bar now has a small icon, and on smaller screens the quieter ones show just the icon.
- **Wipe all tags:** a folder's **More** menu has a red **Wipe all tags**, which removes every tag from its tracks and keeps the audio and the cover. It asks twice, in the middle of the screen, and Activity can undo it.

## 0.14.0 (2026-11-24)

One Settings page for everything Codetta lets you change.

- **All settings in one place:** a new **Settings** page (person icon → Settings) has every setting Codetta has, in plain sections: General, Library, Inbox, Listening, Music apps, Connections and About. Search finds any setting by name, so the file naming pattern is one "naming" away. On a phone it works like your phone's own settings. The account menu is now just quick switches, and the Settings buttons in the inbox, Tidy up and Library health open the right part of the page.
- **New switch:** whether the inbox moves filed albums into your library or only tags them (Settings → Inbox).

## 0.13.1 (2026-11-24)

- **The snap is back up to date:** 0.13.0's snap couldn't be built, so snap installs now get everything from 0.13.0 (music apps in full, the "how sure Codetta must be" setting) with this release.

## 0.13.0 (2026-11-24)

Music apps in full: stars, ratings, play counts, playlists and your play queue are kept and shared by every app, songs convert for mobile data, covers come at the right size, and plays can be scrobbled to ListenBrainz. Plus a setting for how sure Codetta must be before filing on its own, and fixes from two careful reviews.

- **Music apps, the full set:** stars, ratings and play counts are now kept (and shared by every app you connect), with "most played", "recently played", "starred" and "top rated" lists; **playlists** made in any app are kept in Codetta; your **play queue** follows you from one app to another; **bookmarks** for audiobooks and long mixes; artist pictures and similar artists; and richer details apps can show (ReplayGain, MusicBrainz IDs, multiple artists, release types, labels, original dates, disc titles, credits).
- **Smaller files on mobile data:** when an app asks for a lower quality, Codetta converts songs to MP3, Opus or AAC as they play. The Docker image and the snap now include the encoders for it. Covers are sized to what the app asks for, so lists load quickly.
- **Scrobbling to ListenBrainz:** add your ListenBrainz token (Account → Connections → ListenBrainz) and what you play in your music apps and Codetta's own player is added to your listening history.
- **Choose how sure Codetta must be:** the inbox's automatic filing and Tidy up can work with **Strict** (85% match, as before), **Balanced** (75%) or **Relaxed** (65%) matches, set in either place. Whatever the level, every track still has to line up with the album before anything is written, and everything can be undone in Activity. Handy for working through a big library with little to review.
- **Fixes for music apps:** apps that send form posts work, folder browsing can go back up from a top-level folder, web players hosted on other sites can connect, an app's "scan library" button really rescans, and albums with a MusicBrainz ID no longer merge with another album of the same name.
- **Safer picture links for music apps:** artist and album picture links carry a signature that opens only that picture, never your app password, and follow HTTPS behind a reverse proxy. Stars and play counts can't be overwritten when the same song shows up twice (say, a re-download in the inbox); they're added together instead.
- **Other fixes:** turning Autoplay off while it's finding songs no longer queues them anyway; a busy Deezer no longer leaves artists without their picture for a week; a damaged cached artist picture can no longer hang the page; artist folders whose names start with "@" get their pictures and links; and the Docker image's clean-up of tools it doesn't need works again.

## 0.12.0 (2026-11-24)

Listen in your music apps: Symfonium, Narjo, Arpeggi, Feishin, Eclipse and other Subsonic apps can now play your library straight from Codetta.

- **Listen in your music apps:** Codetta can now serve your library over the Subsonic / OpenSubsonic API, so Symfonium, Narjo, Arpeggi, Feishin, DSub, Eclipse and other Subsonic apps can browse, search and play it, with covers, lyrics and similar songs. It's off until you switch it on (Account → Connections, or the new setup step), apps sign in with their own app password, and they can't change your files. See [Listen in your music apps](docs/music-apps.md).

## 0.11.2 (2026-11-23)

Two fixes from your reports: folders whose names start with "@", and an Inbox that could get stuck loading.

- **Folders whose names start with "@" work** ([#5](https://github.com/gavndev/codetta/issues/5)): a folder like `@` or `@Live Sets` at the top of your music folder used to stop the whole library from showing ("Unknown folder: @"). Only Codetta's own areas (the inbox and Recently deleted) are special now, and NAS system folders like Synology's `@eaDir` and `#recycle` are skipped like hidden ones. Thanks to u/Business_Ad_5983 on Reddit for finding it.
- **The Inbox always opens** ([#4](https://github.com/gavndev/codetta/issues/4)): an album filed with another edition than the one Codetta suggested was saved with only its ID, and the Inbox screen then got stuck on "Looking in your inbox…". The full edition details are kept now, an entry with missing details still shows, and one entry that can't be drawn no longer hides the rest. Thanks to BernoldM for tracking it down to the exact line.

## 0.11.1 (2026-11-23)

A tidier Find in MusicBrainz button.

- **A cleaner Find in MusicBrainz button:** its gradient edge no longer clips the inside at the corners, and the ∨ part fills the whole height (it was shorter on phones). Easier to tap on phones too.

## 0.11.0 (2026-11-23)

Autoplay: when an album ends, similar songs from your own library keep playing, picked by your AudioMuse-AI server, ListenBrainz or Deezer. Plus tappable artist names with artist pictures, tidier folder buttons, file names at a glance, and a Library health check that tells a real duplicate from a namesake.

- **Tidier folder buttons:** on computers a folder now shows **Apply preset**, **Organize** and **Find & replace** with their names, and everything else in a **More** menu sorted into *Fix tags* and *Folder*. Phones keep one "…" menu, with the same groups.
- **File names at a glance:** each track shows its file name in small italics under its title (and under the artist on phones).
- **Tap an artist's name** in an album's header, the Artist column or the player to go to that artist: their folder when there is one, otherwise every song they're on. When the credit names several (“Justice & Michael McDonald”, “Yung Lean, Metro Boomin & Future”, “X feat. Y”), a menu lists them all with their pictures. Names that contain an “&” or a comma, like “Simon & Garfunkel” or “Tyler, The Creator”, stay whole.
- **Artist pictures** next to the artist in an album's header and the player, and in the artist menu: an `artist.jpg` in the artist's folder (as Navidrome, Jellyfin and Kodi use), or the artist's picture from Deezer while that connection is on (downloaded once and kept on your server). Without either, the artist's initials.
- **Autoplay:** when an album or folder ends, similar songs from your own library keep playing, listed under **Autoplay** in the player's *Up next*. Turn it on or off with the new ∞ button in the player. Picks come from your own **AudioMuse-AI** server (songs that sound alike), **ListenBrainz** (artists people listen to together, no account) or **Deezer** when you connect them in Account → Connections, and from your library alone when you don't: same artist, then same genre. It only ever plays music you already have. A setup step introduces it. See [Autoplay](docs/autoplay.md).
- **Library health knows a duplicate from a namesake:** "Same song twice" now compares the audio itself in FLAC files. Two tracks with identical audio are flagged even when their titles differ (a download with one remix twice under two names), and the message says one is probably the wrong file. Two versions that only share a name, like a remix with a different guest, are no longer flagged. An MP3 next to its FLAC is still caught.

## 0.10.0 (2026-11-22)

Discogs as a fourth album source, a set of tag tools (change case, fix garbled text, split and join values, tags from file names, paste a tracklist), covers saved as files for Plex and Jellyfin, and three more formats: Monkey's Audio, Musepack and DSDIFF.

- **Discogs:** a fourth album source next to MusicBrainz, Deezer and iTunes, and the one for vinyl, electronic music, white labels and regional pressings. Use **Find in Discogs** (the chevron next to Find in MusicBrainz), type `!dg` in the search bar, or paste a Discogs release or album link into the Find dialog. It brings the label, catalogue number, barcode, country, format, year, styles and per-track credits (producer, mixer, engineer, composer, lyricist, arranger, remixer), with the usual review before anything is written. Pasting a link works as it is; searching needs a free Discogs token, added in Account → Connections → Discogs (it stays on your server and is never shown again).
- **Three more formats:** Monkey's Audio (`.ape`), Musepack (`.mpc`) and DSDIFF (`.dff`, the other DSD format next to `.dsf`), with tags, covers, matching, Organize, ReplayGain and everything else, for 18 file types in all. The Docker image's ffmpeg reads them too.
- **A clearer reason for one odd genre:** MP3, WAV, AIFF and other ID3 files can't store a genre starting with “((” or a bracketed number like “(1)Rock” (ID3 reads those as its old numbered genres). Codetta already refused to save them so nothing changed; now it says why.
- **Save covers as files:** saves each album's embedded cover as `cover.jpg` (or `folder.jpg` / `front.jpg`) in its folder, for Plex, Jellyfin, Kodi and other apps that look for an image file. A PNG cover stays PNG, disc folders count as part of their album, an image of that name already there is kept unless you choose to replace it, and Activity can undo it, putting a replaced file back exactly as it was. In a folder's tools and the folder right-click menu.
- **Paste a tracklist:** copy a tracklist from Discogs, Bandcamp, Wikipedia or a text file and Codetta fills in the titles (and track numbers, discs and artists when the list has them), pairing each line with a file by number or in order. It reads vinyl sides (A1, B2), "Disc 2" headings, "1-03" positions, Wikipedia's quoted titles and Discogs' artist column, works out when lines start with the artist, and skips header rows and totals without catching songs called "Time" or "Total Eclipse of the Heart". When the counts differ or a pair's lengths are far apart, it says so before anything is written. In a folder's tools, the right-click menu and the selection's … menu.
- **Tags from file names:** for downloads with good names and empty tags. Describe how the files are named (`{track} - {artist} - {title}`, or `{artist}/{album} ({year})/{track} - {title}` to read the folders too) and Codetta fills in the tags. It suggests the pattern that fits your files best, shows every change first, keeps tags that already have a value (unless you say otherwise), can treat underscores as spaces, and leaves alone any file that doesn't fit. In a folder's tools, the selection's … menu and the right-click menu.
- **Translations pick the right sentence:** a Spanish message that starts like a shorter one is no longer half-translated.
- **New Actions (Tag tools):** **Change case** (UPPER, lower, Title or Sentence case, on titles, artists, albums, genres or every text tag), **Fix garbled text** (“BeyoncÃ©” → “Beyoncé”, plus Cyrillic, Japanese, Chinese and Korean from old Windows rips; only clear cases change, correct names are left alone), **Split into separate values** and **Join into one value** (“Rock; Pop” ↔ two genres, with the separator you pick), **Remove duplicate values**, and **Keep only the essentials** (removes leftover tags; covers, lyrics and ReplayGain always stay). Like every Action, you see each change first and Activity can undo it.
- **Actions can ask for choices:** some Actions now show a dropdown or two (which tags, which case, which separator), and the preview updates as you change them. Plugins can use this too.
- **Choose the iTunes store:** Account → Album editions has an **iTunes store** setting, for when the store you want to search isn't your preferred edition country. It follows the preferred country by default, and falls back to the US store when the chosen one has nothing. (The rest of [#3](https://github.com/gavndev/codetta/issues/3)'s suggestions arrived in 0.9.6.)
- **Paste an iTunes ID:** besides Apple Music, Deezer and MusicBrainz links, the Find dialog's paste box takes a bare iTunes collection ID (`296393419` or `id296393419`).
- **Spanish:** sentences that count things ("1 pista de 5 cambiaría", "3 archivos no tienen etiqueta…") are now grammatical, with no English words left in them, and the summaries in Find, Tag Presets and Organize are translated in full.
- **Off really means off:** with a connection switched off, or `CODETTA_OFFLINE` on, saving or testing slskd, Lidarr, music server or Discogs settings no longer contacts them. A new test checks that no route reaches the network while connections are off.
- **Clearer Activity entries:** bulk changes (Tag tools, Find & replace, Paste a tracklist, Tags from file names, ReplayGain) now show the values before and after in plain words, instead of things like `None` or `['Rock']`.
- **Errors name files the way you see them:** a failed save says `Artist/Album/01.flac`, not the server's own `/music/...` path.

## 0.9.6 (2026-11-22)

ReplayGain: one volume for every album, measured the EBU R128 way. Plus Find in iTunes that finds the right album, and a sweep for leaks and weak spots.

- **Find in iTunes finds the right album** ([#3](https://github.com/gavndev/codetta/issues/3)): Apple's search stumbles on names like "M.I.A." and fell back to popular albums, so looking for *Kala* showed Fleetwood Mac and Mariah Carey. Codetta now finds the artist first and looks through their albums, and only shows albums that really match: other artists' albums that just share the title stay out when the artist's own is found. Find in Deezer got the same treatment. Thanks to BernoldM for the detailed report.
- **iTunes uses your country's store:** with a preferred edition country set (Account → Album editions), iTunes is searched in that country's store, where some albums only exist, and falls back to the US store.
- **Paste an Apple Music or Deezer link** in Find in MusicBrainz's "Or paste a release link" box to go straight to that album.
- **Search right after an edit** never shows the old tags any more (a rare race when the background indexer was saving the change at the same moment).

- **ReplayGain:** even out the volume, so a quiet album and a loud one play at the same level in Navidrome, Plex, Jellyfin and most players. Open **ReplayGain** on a folder (or right-click a folder or tracks): Codetta measures each track's loudness the EBU R128 way (ReplayGain 2.0), shows the gain every track and album gets, and writes the tags only when you say so. **As albums** keeps an album's quiet and loud songs as the artist meant; **Each track on its own** levels everything. Opus files get the R128 tags Opus players read, and it can all be undone in Activity. The Docker image and the snap now include a small ffmpeg for it; other installs need ffmpeg installed.
- **ReplayGain tags on MP3 and M4A** are now saved where players read them (TXXX and iTunes-style tags, as Picard writes them), not in the old RVA2 frame few players understand.

## 0.9.5 (2026-11-21)

Codetta speaks Spanish, and tracks download one at a time or many as a .zip.

- **Codetta speaks Spanish:** the whole page (menus, dialogs, messages, the setup steps and the server's own messages) is now in Spanish for browsers set to Spanish, and **Account → Language** picks English or Español for each browser. Your music is never translated: titles, artists and folder names always show as they are. Want Codetta in your language? See [Translating Codetta](docs/translating.md).
- **Download tracks:** right-click (or long-press) a track and choose **Download** to get the file itself, tags and cover included. Select several tracks and press **Download** in the selection bar (or the … menu on phones) to get them as one .zip, with their lyrics files and the album's folder layout kept.
- **Phone menus stay on screen:** the selection bar's … menu now opens upwards instead of below the bottom of the screen.

## 0.9.4 (2026-11-21)

Works with your stack: Lidarr and your music server (Navidrome or any Subsonic server, Jellyfin, Emby, Plex) now hear about Codetta's changes straight away. Plus folders as a .zip, cleaner MusicBrainz results and two tag fixes for players.

- **Download a folder as a .zip:** right-click (or long-press) a folder, or use the new download button on a folder's page, to get the folder and everything in it (subfolders, covers, lyrics) as one .zip. It's built while it downloads, so nothing extra is saved on your server and big albums start right away.
- **Works with your music server:** a new Music server connection (Account → Connections, and a setup step) for Navidrome and any Subsonic server, Jellyfin, Emby and Plex. A few seconds after Codetta changes files, the server gets a quick scan, so your edits show up in your player straight away, even on network shares where servers don't notice changes by themselves. Jellyfin, Emby and Plex scan only their music libraries, and **Scan now** asks for one whenever you like.
- **Credits land where players look:** on MP3, the arranger was saved where Navidrome and Picard read the remixer. It now goes with the other credits, and there's a new **Remixer** field (filled in by Find in MusicBrainz too). Arrangers saved by older versions show up as remixers; move them back if needed.
- **Release country on M4A** is saved under the name Picard uses and Navidrome reads. Files saved by older versions still read fine and switch over on their next save.
- **Works with Lidarr:** a new Lidarr connection (Account → Connections, and a setup step) keeps the two in step. After Codetta changes files in Lidarr's folders, Lidarr rescans them straight away, so nothing looks missing or gets downloaded twice. While Lidarr's renaming is on, Organize and Tidy up leave its file names alone and fix tags only. Codetta also warns when Lidarr is set to rewrite tags on all files, which would undo your fixes. Codetta finds Lidarr's folders by itself, even when the two apps call the music folder different things.
- **Plugins are paused:** Codetta no longer loads plugins from `config/plugins/`, and Account → Plugins is gone, until the plugin system can do more. The built-in actions (Remove "feat.", Title Case, Trim spaces) work as before.
- **Cleaner MusicBrainz results:** an artist's page in `!mb` now lists what MusicBrainz's own page does, leaving out release groups made only of bootlegs, promos or fan uploads (fake covers, slowed remixes, stray singles). Search results drop bootleg-only releases too.
- **Easier to read Deezer chip:** the pink end of the Deezer bang chip is a little deeper, so its white text stands out clearly.

## 0.9.3 (2026-11-21)

More than MusicBrainz: search and match with Deezer and iTunes too. Plus a measured efficiency pass, so saving, undo and matching are faster on real disks.

- **Find in Deezer and Find in iTunes:** the Find in MusicBrainz button has a chevron (when Deezer or iTunes is on) that searches just that service, with the same review before anything is written. Handy when MusicBrainz doesn't have an album, or has it with less detail.
- **Bang chips for Deezer and iTunes** look like MusicBrainz's and slskd's: their own colours, with a white mark next to the name. `!dz` also shows a small note that Deezer's search doesn't include release years.
- **Tidy up: Run again** goes through your whole library once more (dismissed albums stay dismissed), and the "Need you" list has a clear heading with a count.
- **A tidier account sheet:** settings are grouped into Library, Online and Account & help, instead of a long run of separate rows.
- **Search Deezer and iTunes from the search bar:** type `!dz` or `!it` and an artist or album. Results show each album's cover, year and track count, mark the ones already in your library, and link to Deezer or Apple Music (or Find in slskd). Each needs its connection switched on.
- **Faster, lighter saving:** matching an album writes each file's tags and cover in one safe write instead of two, and saves an album's files a few at once, so the inbox, Tidy up and Find in MusicBrainz copy half as much and finish sooner on big FLACs. Undo is about three times faster, and batch edits about a quarter faster on real disks. Every file is still synced to disk before it replaces the original.
- **Imports no longer hold up the rest of Codetta:** while a big file is saved, other screens stay responsive.
- **Quicker start-up over the network:** the page asks for all its pieces at once instead of one after another.

## 0.9.2 (2026-11-20)

Quick wins from using the beta: ways to clear lists you're done with, a New folder button, and covers for brand-new releases.

- **New folder:** make a folder from any folder's tools (on phones, under More), or right inside **Move to**, so you can make a folder and move things into it in one go. Activity can undo it while it's still empty.
- **Inbox: Dismiss and Dismiss all** take filed albums off the list. The albums stay in your library; nothing on disk changes.
- **Tidy up: Dismiss and Dismiss all** for albums that need you. A dismissed album is left alone for good (even if you change what Tidy up does) and waits under Dismissed, where Show again brings it back.
- **Library health: Ignore all** ignores every issue on the list you're looking at (all of them, or one kind).
- **Covers in the match review and the inbox:** when MusicBrainz has no cover for a release yet (new releases often don't), Codetta uses the album's other editions, then Deezer or iTunes when they're on, then the cover already in your files.

## 0.9.1 (2026-11-20)

A round of fixes for the beta, most importantly for albums stuck on "Still arriving" in the inbox, and safer updates from here on.

- **Fixed:** an album in the inbox could stay "Still arriving" for ever, even with slskd showing the download at 100%. Codetta judged only by file times, and some setups keep those looking fresh (or put them in the future). Now an album has arrived as soon as slskd says every file is done, or once its files have stayed exactly the same for two minutes, and times in the future are ignored.
- **Fixed:** Tidy up never filed a folder of loose songs (a Downloads folder, say). It matched each song to its album, then refused to move them because they'd land in different folders, a rule meant for albums. Loose songs now go to their own albums, and songs that share an album still never split.
- **Fixed:** Organize, Tidy up and the inbox could put a song next to the same song in another format ("02 Dreams.mp3" beside the album's "02 Dreams.flac"). That file now stays where it is, with the reason, even when the two are numbered differently.
- **Fixed:** with the default settings, a song could be matched to a CD-R edition (usually a promo or bootleg), like "nights" on a CD-R of Blond. CD-R-only editions are now never preferred over a real release.
- **Polish:** sheets have the same breathing room between their message and what follows (Album editions and Report a problem were cramped on phones), Recently deleted has one Done button instead of Close and Done, and Report a problem names the install type plainly (Docker, snap, pipx, pip or a source checkout).
- **Tidy up:** when an album isn't moved because its songs would land in different folders, the note now names those folders (for example "Rumours (1977)" and "Rumours (2004 Remaster) (1977)"), so the odd song out is easy to find.
- **Fixed:** importing a file with a very long name cut off its extension, so it no longer counted as music. Long names are now shortened before the extension.
- **Fixed:** after an import, files that stayed in the Imported folder were always said to have "not enough tags", even when the real reason was that the same song is already in your library. The message now gives the right reason.
- **Import:** files over 2 GB are skipped up front with a clear message, and a dropped connection says so instead of "Failed to fetch".
- **Fixed:** renaming a folder or file to a blank name (just spaces or dots) quietly named it "_". Codetta now asks for a name.
- **Fixed:** the inbox and the !mb explorer shared one cache by mistake, so after the inbox had looked at 500 albums, the next !mb search could fail.
- **Clearer message for numbered genres in MP3, AIFF and WAV:** these formats read a genre that's only a number as one of the old numbered genres ("0" is Blues), so Codetta refuses to save it and now says why, instead of a puzzling "didn't save correctly".
- **Safer updates:** the config folder now records which settings layout it's in. When an update needs to change your settings, Codetta copies them into `backups/` in the config folder first (the last three are kept), and if anything goes wrong it puts them back and says so instead of starting with half-changed settings. Going back to an older version no longer risks your settings: Codetta leaves settings from a newer version untouched and shows a notice.

## 0.9.0 (2026-11-20)

Codetta is now in **beta**.

- **Already in your library:** albums in the inbox that you already have (the same release, or the same album and artist) get a label that opens the copy you have, so a duplicate download is easy to spot and remove.
- **Remove from the inbox:** any album in the inbox can be removed (its files go to Recently deleted), so leftovers never need a trip to the server.
- **Recently deleted** (account menu): see what you deleted, how big it is and how long it's kept, then **Put back** (never over a file that took its place) or **Delete now**. Deleting for good is the one thing that can't be undone, so you type the number of files to confirm; it's also checked on the server and can only ever touch Recently deleted.
- **Import music:** an Import button in the Inbox (and drag-and-drop anywhere on a computer) adds files or whole folders from your computer or phone. They go to your inbox to be matched and filed like any new music, or, without an inbox, to "Imported" in your library, placed with your folder pattern. Files that aren't music get a warning, not a refusal. Big files stream straight to disk, nothing is ever overwritten, and Activity can undo the whole import.
- **Inbox:** a green or red line under the inbox folder says whether Codetta can see it, and where to send new music.
- **Album editions:** a new setting (account menu → Album editions) for which edition Codetta picks when it matches on its own: the album's **original year** (on by default, so a 2011 reissue of a 1977 album is filed as 1977), a preferred format (digital, CD, vinyl) and country, and the standard edition over deluxe ones. When you match an album yourself, **Other editions** lists every edition of it, with the one your settings like best marked Recommended.
- **Tidy up shows you first:** before the first "Fix tags, names and folders" run, you see how a few of your albums would be renamed and moved, and choose Start or Not yet.
- **Report a problem** (account menu): the details a bug report needs (version, how it's installed, recent warnings), ready to copy, and a GitHub issue that opens filled in.
- **Search, with some flair:** while it's idle, the search bar rolls through ideas from your own library ("Search genre: rock", "Search Frank Ocean", "Search album: Blonde"), and goes back to normal the moment you tap it. Tapping it now also offers **Search your library**: artist, album or tag, each with a real example from your music, next to "Search elsewhere" (MusicBrainz, Soulseek).
- **Better matches for single songs:** a loose song with no album tag (a single download, a YouTube rip) is now looked up as a song, with junk like "(Official Audio)", "[Explicit]" or "ft. …" cleaned off, and matched to the album it originally came from (the first edition, not a compilation, live recording or reissue). A song is only filed by itself when it fits closely.
- **Tidy up:** a new setup step (shown once to everyone) asks how Codetta should look after the music you already have: leave it as it is, fix tags only (names stay), or tags plus file names and folders. Codetta then works through your albums one at a time in the background, writes only confident matches, renames only after a confident match, and lists the rest under "needs a look". Every album is its own undoable change. A card on the Library page shows a progress bar and when it started and finished, with Pause, Resume and Change (also in the account menu). It never splits an album across folders, and folders of loose songs are matched song by song.
- **Safer file names in Organize and the inbox:** stand-in tags like "[unknown]", "Unknown" or "Untitled" no longer become names; a file with no title keeps its own name (no more "03 03 - Song"); and a file with no artist or album tags at all stays where it is (marked in the preview) instead of landing in "Unknown Artist / Unknown Album".
- **Deezer and iTunes as album sources:** two new opt-in connections (no account needed) for album details and big covers. They step in when MusicBrainz is off, down, or has nothing that fits (new releases often reach Deezer and iTunes first), in the same Find screen with the same per-file review and undo, and the inbox uses them too. Covers the Cover Art Archive doesn't have now come from them as well. Only the album and artist names you search for are sent, and nothing from them is written as a MusicBrainz ID.
- **Soulseek: pick the source first.** After a search, Codetta lists the best sources with who's sharing, a free slot or their queue, their speed, the quality and every file, and waits for you to choose. Switch it off in Soulseek's settings to let the best source download by itself.
- **Soulseek: lighter on slskd.** One request checks every download at once (instead of one per download), the same search twice shares one request, and if slskd stops answering Codetta waits a little longer each time instead of asking again and again.
- **Soulseek: no more half albums in the inbox.** When a download gives up on one source and moves to another, or you cancel it, the files that already arrived go to Recently deleted instead of staying behind as a second, partial album. Blocklisting a download also sets its files aside there instead of erasing them.
- **Fixed:** a loose song could land on an odd edition of the right album (Björk's "Hyperballad" on a DualDisc's DVD side instead of the CD), because a song search only shows a few editions of each album. Codetta now looks through all of the album's editions for the one your settings prefer that has your song at your file's length. Video-only editions (DVD-Video, Blu-ray, VHS) are no longer preferred, and preferring CDs no longer picks a promo CD-R.
- **Fixed:** in the match screen, a file marked "check this" was squeezed onto one line with its note; the note now sits under the file, in orange.
- **Inbox:** the count at the top says "4 songs" or "2 albums and 3 songs" instead of calling every loose song an album.
- **Fixed:** matching on MusicBrainz could rename real songs to "[unknown]". MusicBrainz lists songs it doesn't know yet (often unreleased tracks on a new soundtrack) as "[unknown]" by "[unknown]", and Codetta copied that over the file's own title and artist. Those placeholders are now ignored, so the file keeps its real names.

## 0.8.5 (2026-11-19)

- **Right-click menu (long press on phones):** for any track or folder: Rename, Move to, Select, Actions, Get info, Find in MusicBrainz, Find in slskd and Delete. It's small and quick, opens right where you clicked, and works on a selection too.
  - **Get info** shows what the tags don't: format, bit depth, sample rate, bitrate, file size, tag type, cover size and location.
  - **Delete** asks once, then moves things to *Recently deleted* for 30 days instead of erasing them, and Activity can bring them back.
  - The MusicBrainz and slskd entries keep their colours.
  - **Move to** and **Rename** work like Organize: nothing is ever overwritten, lyrics files follow their song, and one tap undoes it.
- **Advanced mode, deeper:** switch it on in the account menu for a closer look at your files.
  - Every field in the editor shows how this file actually stores it, in a code font: `TPE1` in an MP3, `©ART` in an M4A, `ARTIST` in a FLAC, or "not in WMA" when the format can't hold it.
  - **Get info** adds the encoder, how many of Codetta's fields the format can store, and the file's full location on the server.
  - **Server log:** a live view of Codetta's own log (what `docker logs` shows) at the bottom of the account menu. It's kept in memory only, only you can see it, it never includes who visited, and anything that looks like a key or password is masked.
- **Fixed:** the raw tag view in Advanced mode failed on M4A files marked as a compilation, and showed production credits in MP3s as unreadable code.
- **Privacy:** a failed sign-in no longer writes the typed username to the log (people sometimes type their password there by mistake).
- **Explicit and Clean presets:** mark a folder or a selection as explicit or clean in one go. They set the advisory tag Navidrome and Apple Music read (1 = explicit, 2 = clean), in every format, including Apple's own field in M4A files. The tag also shows in the editor as **Explicit**, under Release.

## 0.8.4 (2026-11-19)

- **Covers in the grid view:** switch the Library to the grid and every folder shows the cover of an album inside it, artists included. Nothing extra is read from your disk: the covers come from the search index.
- **Easier to tap on phones:** every button, field and toggle is now at least 44 points tall, as Apple recommends. The search bar responds anywhere you tap it, not just on a thin strip in the middle.
- **Selecting tracks on a phone:** the bar at the bottom no longer runs off the screen. Preset, Replace and Actions now share a "…" menu next to Edit.
- **Safer moves:** Organize, Rename folder and the inbox now move a file in a way that can never replace another file that appears at the same name at the last moment (say, a download finishing). Very long file names also move between disks correctly now.
- **Saves survive power cuts better:** after a file is safely swapped in, its folder is flushed to disk too.
- **Fixed:** filing the same inbox album twice at once (a double tap, or "File all" while it was filing itself) could mark a successfully filed album as failed. A second request is now turned away.
- **Fixed:** a double tap on Undo could run the same undo twice, and undoing a move whose folder no longer exists showed a server error instead of saying why.
- **Fixed:** after saving, going back to a search or a grid could still show the old tags or cover until you reloaded.
- **Fixed:** a MusicBrainz match that saved the tags but not the cover left search and Library health showing the old tags.
- **Fixed:** pressing Ctrl/Cmd+S twice quickly saved everything twice (and logged it twice). A save already under way now just carries on.
- The "/" shortcut for search no longer jumps behind an open dialog.
- **Fixed:** applying a Tag Preset to a folder stopped part-way if one file couldn't be opened (say, a permissions problem), and the files it had already changed weren't in Activity, so they couldn't be undone. Now that one file is reported and the rest carry on, all undoable.
- **Library health's one-tap fixes** check the album again first if anything changed since the list was made.
- **What's new** shows its links properly (they opened as plain text before) and they now open on GitHub.

## 0.8.3 (2026-11-19)

(0.8.2 was tagged but never released: our tests caught the Library health bug below just in time.)

- **Snap:** `sudo snap install codetta` on Ubuntu and other Linux systems, for Intel/AMD and ARM. It updates itself. See [On your own computer](docs/install.md#on-your-own-computer).
- **MusicBrainz, more patient:** when it's busy or slow, Codetta now waits longer (20 seconds instead of 8), tries up to three times with a growing pause, and waits as long as MusicBrainz asks. Fewer "busy" and "couldn't reach" errors.
- **Fixed:** Library health said every album "isn't matched on MusicBrainz yet", even matched ones. Your search index is rebuilt once after updating so it can tell them apart.
- **Fixed:** right after Codetta first reads your library, Library health could briefly show an incomplete list from part-way through. It now waits for the full answer.
- New screenshots and an animated README header, with real albums.

## 0.8.1 (2026-11-19)

- **Run it on your own computer:** no server or Docker needed. `pipx install codetta`, then `codetta` opens your Music folder in the browser (Linux and macOS; Windows support is coming). `codetta set-password` and `codetta sign-out-all` work there too. See [On your own computer](docs/install.md#on-your-own-computer).
- **Fixed:** an album now lists its tracks by track number, not file name, so after a MusicBrainz match renumbers them they're in the right order straight away.

## 0.8.0 (2026-11-18)

- **Big libraries, much faster** (measured on 105,000 tracks):
  - Reading your library the first time is about **4× faster** (139 → 34 seconds): helper processes share the work, then stop. `CODETTA_INDEX_WORKERS` sets how many.
  - A folder of **5,000 tracks opens in a quarter of a second** on the server (was 6.5 s) and draws on screen without freezing: the first screenful at once, the rest a batch at a time.
  - The Library page with 2,000 folders draws in a quarter of a second, without a freeze.
  - **Search** of everything: 1.5 s → 0.26 s; tag searches like `genre: jazz` 0.27 → 0.07 s.
  - **Library health** checks 10,000 albums in under 4 seconds (was 7), then shows its last answer instantly and re-checks in the background after changes. Long lists load 200 at a time with **Show more**.
  - **Changing a tag on 1,000 files** at once: 10.7 → 5.6 seconds, still one safe write per file and one undo.
  - **Memory** on a 100,000-track library: about 130 MB (was up to 500 MB).
- **Find & replace** in tags, for a folder, a selection or search results: remove "(Official Audio)" from every title, turn "ft." into "feat." Pick one tag or all text tags, match case, or use a pattern (regex). You see every change first, and Activity can undo it.
- **Actions:** one-tap tidy-ups with a preview: **Clean up titles** (removes "(Official Video)", "[Explicit]", "(Lyrics)", "(Free DL)"…), **Write features as "feat."**, **Title Case** and **Trim spaces**.
- **Plugins:** add your own actions, or ones other people wrote. Put a plugin's folder in `config/plugins/` and turn it on in **Account → Plugins** (they're off until you do). The built-in actions are written the same way. See the [plugin guide](docs/plugins.md).
- **Rename folder:** every file moves with it, nothing is overwritten, and it's one undo.
- On phones, Organize, Find & replace, Actions and Rename folder are in a **…** menu next to the album's other buttons.
- **Privacy, written down:** [PRIVACY.md](PRIVACY.md) says what Codetta keeps and what it sends (nothing, until you turn a connection on). No tracking, analytics or telemetry of any kind, and tests now check that it stays that way.
- **Glass, grounded:** menus and the search suggestions have more body, so what's behind them is a soft hint instead of readable text.
- Your search index is rebuilt once after updating (it now keeps a sort order, so results come back in library order without extra work).

## 0.7.1 (2026-11-18)

- **Frosted glass:** sheets, menus, notifications, toasts, the selection bar and the now-playing pill float on frosted glass, with the page blurred softly behind sheets (solid panels where blur isn't available or "reduce transparency" is on).
- **Fresher motion:** one quick, springy curve everywhere. Sheets settle in, toasts and menus pop, buttons give a little when pressed, folders lift on hover, the first rows ripple in when you change pages, and covers settle into place. The Control Center opens with the same quick motion as the other sheets. "Reduce motion" is respected.
- Rounder buttons and badges, to match.
- **Tag Loadouts are now Tag Presets**, everywhere. Your saved ones move over by themselves (from `config/loadouts/` to `config/presets/`).
- **Compact actions:** Apply preset, Organize and (on phones) Select are icon buttons now, and show their name when you point at them. On phones the album's actions fit on one row.
- **A real player:** pressing play queues the rest of the album (or search results) after the track, and it carries on to the next one by itself. **Shuffle**, **previous** and **next** (also from your lock screen and headphones). Tap the now-playing pill for the full player: a big cover, **Up next** (jump to any track, or take one out) and **Lyrics**: synced lyrics follow along line by line (tap a line to jump there), plain lyrics show as they are. Lyrics come from the track's tag or a `.lrc` file next to it.

## 0.7.0 (2026-11-18)

- **Library health** (Level Up #4): a card on the Library page ("23 things to look at") opens one list of what's worth fixing across your whole library: albums that show up split in your player (album name, album artist or year spelled differently, features without an album artist), missing tracks, the same track number twice, missing disc numbers, no cover or a small one, missing basic tags, the same album in two folders, the same song twice, unreadable files, and MP3s inside a FLAC album. It reads Codetta's search index, so checking thousands of albums takes under a second and no music file is opened. Obvious fixes are one tap ("Use “Kehlani” as the album artist", "Number from file names", "Number from disc folders"), with a preview first and one undo in Activity; everything else opens the album, Find in MusicBrainz or (if connected) Find in slskd. Ignore anything you're happy with, and switch any check off under **Checks**. Library health is optional as a whole: a short setup step asks whether you want it (handy to leave off if your library is named exactly the way you want it), and **Account → Library health** switches it on or off any time. Off means no card and nothing is checked.
- **Search anything:** the search bar now says "Search anything" and, when you tap it, offers the places you can search besides your library. **`!mb`** (new) searches MusicBrainz for artists and releases: an artist page (who they are, years active, links, every album, EP and single) and a release page (cover, label, catalog number, tracklist), each marked **In your library** when you have it, with **Open in library**, and **Find in slskd** if that's connected. Each bang is offered only while its connection is on. Back and forward work across these pages.
- The search bar opens wider while you use it and settles back with a softer motion, and its suggestions fade in and out.
- **Account, redesigned** (try it): it now grows straight out of your profile picture like Control Center, on frosted glass, with tiles that light up for Theme, Library health and Advanced mode, corners that follow the panel's curve, and Connections and Password opening in place.
- **You can always tell it's working:** a thin line under the top bar while Codetta waits on the server, a clear "Looking up … on MusicBrainz" page with placeholders while MusicBrainz answers, and a busy state when a Soulseek search is sent. If MusicBrainz says it's busy, Codetta waits a moment and tries once more.
- **Input checks everywhere:** every field the server accepts has sensible limits, IDs are checked before anything else happens, slskd's address and API key are checked as you save them (with a clear message in the form), and searches need at least two letters or numbers.
- Updates reach your browser right away: Codetta's script and styles are now always checked with the server before a cached copy is used.
- **README:** Codetta is presented as what it mainly is, a manager for your music library (fix tags, match on MusicBrainz, organize, bring in new music); Soulseek through slskd is one optional integration among the connections.

## 0.6.2 (2026-11-18)

- **Security:** a downloaded file's tags can no longer steer where Organize or the inbox puts it. A name starting with "@" (like an album artist "@replaced") used to point at one of Codetta's own folders; it now becomes "＠", which looks the same. The inbox can no longer be set to the folder that keeps replaced albums, and a Soulseek download is only ever matched to files that arrived for it (an older album in the inbox with the same file names is never taken for it, so blocklisting can't delete it). One look at the inbox also stops after 5,000 folders.
- **Faster on phones:** the page, its script and styles and every API answer are now sent gzip-compressed (about a quarter of the size; the app's code goes from about 310 KB to 80 KB). Audio, images and fonts are sent as they are.
- **Faster folders:** Codetta remembers the tags of files that haven't changed, so opening a folder again doesn't read every file again. Any change, by Codetta or another program, is picked up straight away.
- **Less disk:** Soulseek download progress is saved every 30 seconds instead of every few seconds, finished requests keep a summary instead of every file list, and the most recent 50 requests are kept.
- **Replaced albums are kept for 30 days** (like "Recently Deleted"), then removed. Undo works until then.

## 0.6.1 (2026-11-18)

- **Fixed:** on phones, the notifications panel and pop-ups ran off the left edge of the screen (the bell moved in from the edge with 0.6.0's new top bar). They now always stay on screen, and are a little more compact on phones.

## 0.6.0 (2026-11-18)

- **Soulseek through slskd** (Level Up #3): a new connection for people who run [slskd](https://github.com/slskd/slskd). Type `!slskd` in the search bar and it becomes a **slskd** chip: what you type next is searched on Soulseek (`*` works as a wildcard for filtered names, like `*-Pain`). Or press **Find in slskd** on an album to fill the search bar with its artist and album, ready to edit. Codetta picks the best copy (lossless first by default, then free upload slots, queue and speed), downloads it into your inbox, moves on to the next copy if one fails or stalls, and asks before it joins your library: **Import**, **Blocklist & try next**, or **Choose another**. A download from an album's button replaces that album (the old copy is kept so Activity can undo it). Turn off *Review each download* to let exact MusicBrainz matches file themselves. Set it up in the new setup step or **Account → Connections**; Codetta warns you if slskd isn't sharing a folder, since Soulseek users often refuse people who share nothing. `CODETTA_SLSKD`, `CODETTA_SLSKD_URL`, `CODETTA_SLSKD_API_KEY`.
- **A roomier top bar on phones:** the tools sit beside the logo and the search bar gets its own full-width row, with a **Cancel** button that slides in while you use it (like iOS). On computers the search bar widens while you use it.
- The Inbox's **Soulseek** and **Settings** are proper buttons now.
- **Download progress:** an album that's still arriving in the inbox shows a progress bar with how many files are in and roughly how long the rest will take (from slskd, for anything downloading there, started from Codetta or not). Soulseek downloads in the Soulseek sheet show the time left too.
- **README:** rewritten for what Codetta is now: find, import, match, fix and file your music, with an updated comparison table and FAQ.

## 0.5.0 (2026-11-18)

- **Import inbox** (Level Up #2): pick the folder new music lands in (downloads, rips). Codetta groups it into albums (disc folders join their album; loose tracks are one item each), finds each on MusicBrainz (by tags, then by sound if AcoustID is on), and files it into your library: MusicBrainz tags + your Organize pattern, each an undoable activity entry. Confident matches show "Ready to file" (or file themselves if you allow it); the rest wait for a review in the familiar match dialog. Albums already in your library are never overwritten. Inbox button in the top bar with a count; optional check every 15 minutes (off by default so idle disks can sleep). The inbox can be a folder outside your music folder: mount your downloads (e.g. slskd's) at `/inbox` (or set `CODETTA_INBOX_DIR`); files are copied across, checked, then removed from the downloads folder. Albums that are still arriving wait until their files have been still for 2 minutes.
- **Easier setup:** after creating your account, a few short steps: online features, how your folders should be named, and where new music arrives. Each is skippable and changeable later. Existing installs see only the new steps, once.
- **What's new:** this changelog in the app. It pops up once after setup and after each update, and there's a "What's new" link in the footer, in Account, and on the sign-in screen.
- **Now playing:** a pill grows out of a circle at the bottom of the screen while a track plays: cover (turning like a record), title, artist, time, play/pause, stop, and a thin line you can drag to seek. Music keeps playing while you browse; tap the title to jump back to its album.
- **Notifications:** a bell next to your account picture. Things Codetta does in the background (the inbox finished looking things up, an album filed itself, a new version is out) pop out of the bell for a few seconds, and the bell keeps the list. Tap one to go straight there.
- **Fixed:** an album's genre chip only showed the first genre when genres were separated with ";". It now lists every genre, separated by commas, however the file separates them (";", ",", "|" or separate values).

- **Organize** (Level Up #1): rename and move files into folders from their tags with a pattern like `{albumartist|artist}/{album}[ ({year})]/{disctrack} {title}`. Presets, one-tap tag buttons and a live example; a preview of every move before anything happens. Names are made safe for any filesystem or network share, nothing is ever overwritten (conflicts are listed instead), lyrics files and the album's cover, booklet and scans move along, and emptied folders are tidied away. One undoable entry in the activity log. Files without artist/album tags are flagged before they'd land in "Unknown Artist".

- **Play a track** from the list: a play button at the end of every row (it grows to "Play" when you point at it). Plays the file straight from your server, with seeking and lock-screen/headphone controls. Nothing is converted or cached; formats your browser can't play (WMA, DSF, WavPack…) get no button.
- **Multi-disc albums** read like a streaming service: a "Disc 2" line (with the disc subtitle) between discs, tracks grouped by disc, and pointing at a row shows "2/01". The disc icon spins when you point at it, and slowly while that disc is playing.

## 0.4.1 (2026-11-18)

- The dashboard icons (`/static/icons/`) are now included in the Docker image (0.4.0 left them out).

## 0.4.0 (2026-11-18)

- **Offline unless you opt in.** Online features are now *connections*, all off until you choose. After creating your account (or on first start after upgrading) a welcome card asks: stay offline, or turn on online features, with a switch for each one saying exactly what it sends and where. Change them any time in **Account → Connections**. `CODETTA_MUSICBRAINZ`, `CODETTA_LYRICS_LOOKUP` and `CODETTA_UPDATE_CHECK` (`on`/`off`) lock a switch from your compose file; `CODETTA_OFFLINE=on` blocks them all.
- **Changed:** Find lyrics and the update check used to be on by default. They're now off until you turn them on (the welcome card offers this once).
- **Match on MusicBrainz:** find the release for an album folder (or selected tracks) by its tags or a pasted musicbrainz.org link, compare editions (year, country, format, label, catalog number, track count, match score), then review a per-file preview before writing. Files are paired with tracks by disc/track number, then title and length, and any pairing can be changed. Choose the fields (titles, credits from recording and work relationships, release details, sort names, MusicBrainz IDs and ISRCs, genres), replace or only fill empty tags, and add cover art from the Cover Art Archive. One activity entry, undoable as a whole (tags and cover together). Respects MusicBrainz's one-request-a-second limit; `CODETTA_MUSICBRAINZ_URL` points it at your own mirror.
- **Identify by sound (AcoustID):** a new connection that recognises tracks by their audio, even untagged ones. In the match dialog, **Listen** fingerprints each file on your server with Chromaprint's `fpcalc` and sends only those codes and track lengths to AcoustID. Releases holding most of your tracks are offered first ("9 of your 10 tracks are on it"), and files pair with their exact recordings. The Docker image now includes Chromaprint's official static `fpcalc` (about 9 MB, checksum-verified). `CODETTA_ACOUSTID`, `CODETTA_ACOUSTID_KEY`, `CODETTA_FPCALC`.
- MusicBrainz IDs (release, release group, recording, release track, artist, album artist, work) and `script` are stored the way Picard writes them in every format, including M4A and WMA.
- **Find in MusicBrainz** button on album pages, beside the genre (phones: "Find", first in the action row), with a MusicBrainz-coloured edge that shifts and glows on hover.
- **Dashboard icons:** the Codetta icon in full colour, light (for dark dashboards) and dark (for light dashboards), as SVG, PNG and WebP, served at `/static/icons/` so Homepage, Homarr or Dashy can point straight at them.
- Account → Connections opens and closes (the closed row says what's on), and the sound lookup button reads **Listen** → **Listening…** while it works.
- With sign-in turned off, the account button now opens Settings, so connections and Advanced mode stay reachable.

## 0.3.1 (2026-11-18)

- The browser tab and home-screen icon now update to the new logo right away (they were being kept from the browser's cache).

## 0.3.0 (2026-11-18)

- A new look, "liner notes": Codetta now reads like the credits pages of a CD or LP booklet. New lowercase wordmark and icon, the Schibsted Grotesk typeface (bundled), booklet-white and booklet-black themes, and ink rules and hairlines instead of boxes.
- Each album lends Codetta a colour picked from its cover (adjusted for readable contrast), used for the active track, changed fields, section heads and the logo's square, crossfading as you move between albums.
- Album folders open as a booklet spread: large cover, album title, artist, year, track count and total runtime, and a genre chip. Columns that would repeat the same value on every row (album, artist, format, cover) are left out; phones show track numbers.
- The editor reads like a credits sheet: labels beside values on hairlines, with the field box appearing when you point at or edit it.
- Sign-in is a clean title page; the folder grid is a contents page; phones show one back link instead of a cramped breadcrumb.
- Accessibility: text on coloured fills switches to dark in dark mode for readable contrast; checkmarks are drawn icons.

## 0.2.0 (2026-11-17)

- 10 more formats: WAV, AIFF, DSF (DSD), TrueAudio, MP2, WavPack, WMA, M4B audiobooks, Ogg FLAC and Speex, with album art and every editor field on each. Codetta now handles 15 file types.
- Sort names (title, artist, album, album artist, composer) and classical fields (work, movement, movement number and count, show movement) plus subtitle, stored where Picard puts them in every format.
- Advanced mode (account menu): a Raw tags section in the editor lists every stored field exactly as the file has it (ID3 frames, MP4 atoms, Vorbis comments, APEv2 items, WMA attributes, pictures). Read-only.
- Lyrics: plain or synced (LRC) in a roomy editor box with a "Synced lyrics · 42 timed lines" hint; stored where players look (Vorbis LYRICS, ID3 USLT, MP4 ©lyr, APE Lyrics, WM/Lyrics). Long values are shortened in the activity log (undo still restores the full text).
- Find lyrics: looks the track up on LRCLIB (only when you press it, sending artist, title, album and length), shows a preview, and offers synced or plain lyrics as an unsaved change. `CODETTA_LYRICS_LOOKUP=off` hides it. First of Codetta's online providers (MusicBrainz and Last.fm will follow the same pattern).

## 0.1.1 (2026-11-17)

- README rewritten as a short landing page; details moved to `docs/` (install, configuration, features, FAQ), plus `SECURITY.md` and `CONTRIBUTING.md`.
- README: an honest comparison with MusicBrainz Picard, beets and Metadata Remote.
- A quiet footer on the sign-in screen and under the track list: GitHub link · Made with ♥︎ · version.

## 0.1.0 (2026-11-17)

First release.

- Edit tags on FLAC, MP3, M4A, OGG Vorbis and Opus files, one track or many at once.
- Navidrome / OpenSubsonic tag set (credits, mood, label, release type, multiple artists…), stored the way MusicBrainz Picard does.
- Save to folder, copy & paste tags, smart suggestions from the folder, and hints for dates and multi-value fields.
- Album art: add, replace or remove embedded covers as part of a save, for one track, a selection or the whole folder; thumbnails on every track row.
- Tag Loadouts with placeholders and a preview before writing.
- Filter a folder by tag; folders as a list (default) or grid.
- Works with any language: every script and emoji round-trips exactly; accent-insensitive search; right-to-left names display correctly; sorting ignores case and accents; file names that aren't valid UTF-8 are skipped with a note instead of breaking the folder; emoji get a gentle tip, never a block; commas in names (e.g. "Tyler, The Creator") are never flagged.
- Comma-separated genres and moods ("Hip-Hop, Trap, Rap", as Navidrome splits them by default) are saved as typed and filter by each part.
- Activity log of every change, with old and new values, and undo/redo straight from the log (files edited again since are left alone).
- Safe writes: temporary copy, verify, atomic swap; symlinks, hard links, permissions and cover art preserved.
- Sign-in with hashed passwords, 30-day sessions, lockout and password reset from the server.
- Profile pictures: a round photo of your choice in the top bar and account menu (JPEG, PNG, WebP, GIF, AVIF, and HEIC on iPhone/Safari).
- Version shown on the sign-in screen and account menu, with a check for new releases.
- Large folders stay fast: a 2,000-track folder opens in under a second and filters in a quarter of a second; a shared album cover downloads once.
- Simultaneous saves to the same file (two devices, a double-tap) can no longer lose an edit.
- Security hardening: strict Content Security Policy and security headers, cross-site request protection, request size limits, album art only ever served as an image, stronger password hashing (upgraded automatically at sign-in), optional `CODETTA_ALLOWED_HOSTS`.
- Search your whole library by tag: `genre: rap, hip-hop`, `artist: drake`, `year: 2024`, or plain words. Commas mean "or", and matching is word-aware ("rap" doesn't find "Trap") and accent-insensitive. Results can be selected and edited like a folder. Backed by a small index in the config folder that updates in the background and right after every edit.
- Ready-made Docker image for Intel/AMD and ARM servers: `ghcr.io/gavndev/codetta`. Install with one compose file, update with `docker compose pull`.
- The container runs as your user, with a health check and read-only filesystem.
- Small footprint: a ~100 MB image (Alpine), ~70 MB of memory, a search index of about 2 KB per track, and no background disk activity when idle (the library is re-checked when you search, at most every 15 minutes), so hard drives can spin down. No per-request access log filling up Docker's logs.
- First-run setup only works from home networks, Tailscale or the server itself (`CODETTA_ALLOW_PUBLIC_SETUP` to override), so nobody on the internet can claim a fresh install.
- Requests are bounded (at most 1,000 files and 100,000 characters per tag value), and a file listed twice in one request is edited once. Big Save to folder jobs are sent in batches automatically.
- On desktop, the selection bar and notifications no longer cover the editor's activity log when the editor is open.
- On phones, value suggestions for half-width fields (Genre, Disc) are wide enough to read.
