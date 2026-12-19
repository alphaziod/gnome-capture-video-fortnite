# Maintenance guide

## Files (`capture-video@saya/`)

| File | Role | Needs GNOME Shell |
|---|---|---|
| `extension.js` | Quick settings menu, F9, detects the Fortnite window, starts `backend.py` through `systemd-run` | yes |
| `backend.py` | Capture process: engines, clip cutting, folders, notifications | no |
| `obsmoteur.py` | Hidden OBS in headless gamescope, used for the Fortnite buffer | no |
| `obs-pilote.py` | Script loaded by that OBS, driven by files | no |
| `fortnite.py` | Log and replay parsing, event grouping (`LogFile`, `ReplayFile`, `Grouper`, `Watcher`) | no |
| `bots.py` | Sorts bot-only clips into `Bots/` | no |
| `decodeur/` | .NET program giving the bot flag of each lobby player | no |

Everything but `extension.js` can be reused outside GNOME Shell.

## Extension and backend protocol

Run as `backend.py DIR record|buffer|auto SECONDS PRESET scale|crop`. `DIR` must be `$XDG_RUNTIME_DIR/capture-video-*`.

- Commands: the caller creates `DIR/save` or `DIR/stop`.
- State: `DIR/status` holds `selecting`, `recording`, `buffer` or `stopping`.

## Rules

- Read-only towards the game: log and replays only, never its process memory or files.
- The buffer must survive any error in clip detection or sorting.
- Log times are UTC, replay times are local. The replay clock can be shifted by a constant for a whole match (12 s seen): `bots.shift()` handles it.
- Fortnite fills replay blocks after reserving them: an event counts as read only once complete.
- `extension.js` changes need a logout. Python changes load at the next capture.
- Do not commit binaries, replays, game logs or anything from `~/.local/state/capture-video-saya`.
- New code comments are in English. Older ones are in French.
