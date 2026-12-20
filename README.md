# Capture vidéo: GNOME replay buffer with automatic Fortnite clips

[Français](README.fr.md) · [Release notes](CHANGELOG.md)

A GNOME Shell extension that records your screen, keeps a replay buffer in RAM, and cuts Fortnite clips by itself on Linux.

The menus, notifications and file names are in French for now.

## What it does

- **Normal recording** of a screen or window, from the quick settings.
- **Replay buffer** in RAM, up to 6 hours: press F9 to save it.
- **Automatic Fortnite clips**: the buffer starts with the game and stops after it. Each kill, knock, death and win becomes a clip, from 30 s before to 15 s after. Close actions share one clip.
- **Tidy folders**: `Videos/Fortnite/<day>/Partie N - <time> - <skin> - Top N/`.
- **Bot clips apart**: clips where every victim is a bot go to a `Bots` subfolder.
- Two audio tracks: system and microphone.

## Requirements

Built for one specific setup. It may need changes on yours.

- GNOME Shell 51 on Wayland, with systemd
- An AMD graphics card that encodes AV1 through VAAPI, as `/dev/dri/renderD128`
- `ffmpeg`, `python-cryptography`, `libnotify`, `xdg-user-dirs`
- `gpu-screen-recorder` (6.2.3 tested), for recording and the manual buffer
- `obs-studio` and `gamescope`, for the Fortnite clips
- Fortnite started through Heroic inside gamescope, with its prefix in `~/Games/Heroic/Prefixes/Fortnite`. For another place, change `SAVED` in `fortnite.py`.
- Replay recording turned on in Fortnite's settings
- Optional: the .NET 11 SDK, for the exact bot flag. Without it, bots are guessed from the ids seen in several matches.

## Install

```
git clone https://github.com/alphaziod/gnome-capture-video-fortnite
cd gnome-capture-video-fortnite
./install.sh
```

Log out and back in, then run `gnome-extensions enable capture-video@saya`.

The first time Fortnite starts, GNOME asks what to share: pick the **Window** tab, then **gamescope**.

The Fortnite preset caps the replay resolution. At startup, the extension checks the game window, its monitor and fractional scale. A window or monitor at 1920 × 1080 or below limits the session to 1080p without changing the saved preset. If the monitor is unknown, the selected preset is used.

OBS fits the whole window directly to the output canvas. Moving between monitors keeps the replay buffer and encoded resolution intact. The preset is recalculated when the next buffer starts.

## Privacy and anti-cheat

- It only reads files Fortnite writes itself: its log and its replays. It never reads or changes the game's memory or files. This project is not affiliated with Epic Games, and nobody there has approved it.
- Videos stay on your computer.
- One network request: the id of your skin goes to [fortnite-api.com](https://fortnite-api.com) to get its name, which is then cached.

## Known limits

- If gamescope crashes during a match, the replay can be unreadable: that match's clips are kept but not sorted.
- GNOME can ask again which window to share after a restart of the game.
- When the buffer stops, OBS has 10 seconds to exit before the extension shuts down its private display as a fallback.
- A Fortnite update can change the log or replay format and break detection.

## Credits

- [gpu-screen-recorder](https://git.dec05eba.com/gpu-screen-recorder/about/), [OBS Studio](https://obsproject.com) and [gamescope](https://github.com/ValveSoftware/gamescope)
- [FortniteReplayDecompressor](https://github.com/Shiqan/FortniteReplayDecompressor) (MIT), downloaded from NuGet at install time

AI tools used for this work: Claude and Codex.

License: [GPL-3.0](LICENSE)
