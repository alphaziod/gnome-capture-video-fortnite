"""Sort clips whose victims are all player bots into "<match folder>/Bots/".

decodeur/ (FortniteReplayReader) reads the replay Fortnite saves and gives the exact bot flag of every
lobby player, stored in LOBBY ({account id: true = bot}). Map NPCs (Aria, Vexx...) have no account id,
so they never count: only player bots do (Saya, 2026-12-19).

If a replay cannot be decoded, fall back to a guess: bots come from a fixed pool, so an id seen in at
least two different matches is a bot (right 150 times out of 150 against the exact flag).
"""
import datetime
import json
from pathlib import Path
import re
import struct
import subprocess
import threading

import fortnite

STATE = Path.home() / ".local/state/capture-video-saya/bots.json"
LOBBY = STATE.with_name("lobby.json")
CLIP = re.compile(r"^(\d\d)h(\d\d)m(\d\d) - .* - (\d+) kills?\.mkv$")  # kills only: no death, knock or TOP 1
DECODEUR = Path(__file__).resolve().parent / "decodeur/bin/decodeur.dll"
DELAI = 10      # s; a replay takes under 1 s, this is only a safety net
_lock = threading.Lock()
ECART = 9.0     # log time vs replay time of the same kill (s)
DERIVE = 30.0   # largest constant shift accepted between the replay clock and the log (s)


def _load():
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {"me": None, "files": {}, "matches": {}}


def _me(saved):
    try:
        with open(saved / "Logs/FortniteGame.log", "rb") as log:
            for line in log:
                found = fortnite.LOCAL_ID.search(line)
                if found:
                    return found.group(1).decode()
    except OSError:
        pass
    return None


def decode(path):
    """{id: is_bot} for the lobby, empty if the decoder fails or loops."""
    try:
        out = subprocess.run(["/usr/bin/nice", "-n", "19", "/usr/bin/dotnet", str(DECODEUR), str(path)],
                             capture_output=True, text=True, timeout=DELAI, check=True).stdout
        return {k: v == "1" for k, v in (line.split("\t") for line in out.splitlines())}
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        fortnite.journal(f"BOTS : {path.name} non décodé ({type(error).__name__})")
        return {}


def _lobby():
    try:
        return json.loads(LOBBY.read_text())
    except (OSError, ValueError):
        return {}


def _write(path, value):
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value))
    temp.replace(path)


def update(saved=fortnite.SAVED):
    with _lock:
        return _update(saved)


def _update(saved):
    """Read new or grown replays into the registry. Matches are keyed by start time, not by file name:
    a replay renamed in the game must not count as a second match."""
    state = _load()
    state["me"] = _me(saved) or state["me"]
    if not state["me"]:
        return state
    changed = False
    lobby = _lobby()
    decoded = state.setdefault("decoded", {})
    for path in sorted((saved / "Demos").glob("*.replay")):
        try:
            size = path.stat().st_size
            if state["files"].get(path.name) == size == decoded.get(path.name):
                continue
            replay = fortnite.ReplayFile(path)
            replay.poll(bytes.fromhex(state["me"]))
        except (OSError, ValueError, struct.error) as error:
            fortnite.journal(f"BOTS : replay illisible {path.name} ({error!r})")
            continue
        if replay.start is None:
            continue
        state["files"][path.name] = size
        state["matches"][str(int(replay.start))] = {
            "players": sorted(p.hex() for p in replay.players),
            "kills": [[when, victim.hex()] for when, victim in replay.kills]}
        lobby.update(decode(path))
        decoded[path.name] = size
        changed = True
    if changed:
        _write(LOBBY, lobby)
        _write(STATE, state)
    return state


def known(state):
    seen, bots = set(), set()
    for match in state["matches"].values():
        players = set(match["players"]) - {state["me"]}
        bots |= seen & players
        seen |= players
    lobby = _lobby()
    return {p for p in bots if lobby.get(p, True)} | {p for p, bot in lobby.items() if bot}


def stamps(path):
    """Possible times of a kill clip, from its name. Empty if it is not a kill clip."""
    found = CLIP.match(path.name)
    if not found:
        return []
    h, m, s, _ = map(int, found.groups())
    try:
        day = datetime.datetime.strptime(path.parent.parent.name, "%Y-%m-%d")
    except ValueError:
        return []
    # The day folder is the day the match started: a clip after midnight belongs to the next day.
    return [(day + datetime.timedelta(days=extra, hours=h, minutes=m, seconds=s)).timestamp() for extra in (0, 1)]


def shift(clips, kills):
    """Constant offset of the replay clock for one match (13 s on 2026-12-19 at 07:42, usually 1 s).

    Trusted only if it lines up every kill clip of the match, and at least two; otherwise 0.
    """
    times = [t for t in map(stamps, clips) if t]
    if len(times) < 2:
        return 0.0
    tries = {when - t for clip in times for t in clip for when, _ in kills if abs(when - t) < DERIVE}
    good = [d for d in tries if all(any(abs(when - d - t) < 2.5 for t in clip for when, _ in kills) for clip in times)]
    return sorted(good)[len(good) // 2] if good else 0.0     # the middle: an edge can pick the wrong kill of a pair


def victims(path, kills, late=0.0):
    """Victims of a clip, from its name (time of the first kill, number of kills). None if unsure."""
    for stamp in stamps(path):
        near = [i for i, (when, _) in enumerate(kills) if abs(when - late - stamp) < ECART]
        count = int(CLIP.match(path.name).group(4))
        # Closest first; a candidate that cannot start such a group (second kill of a pair) is skipped.
        for first in sorted(near, key=lambda i: abs(kills[i][0] - late - stamp)):
            group = kills[first:first + count]
            if len(group) == count and all(b[0] - a[0] <= fortnite.FUSION + ECART for a, b in zip(group, group[1:])):
                return [victim for _, victim in group]
        if near:
            return None
    return None


def sort_clips(movies, skip=None, state=None, dry=False):
    """Move bot clips to Bots/. skip = name of the clip still being rewritten. Returns the moves."""
    state = state or update()
    bots = known(state)
    kills = sorted((when, victim) for m in state["matches"].values() for when, victim in m["kills"])
    moves = []
    late = {}
    for path in sorted((movies / "Fortnite").glob("*/Partie */*.mkv")):
        if path.name == skip:
            continue
        match = path.parent
        if match not in late:
            # Clips already in Bots/ count too, or the shift would be lost once they are moved.
            late[match] = shift([match / p.name for p in match.rglob("*.mkv")], kills)
        hit = victims(path, kills, late[match])
        if not hit or not all(v in bots for v in hit):
            continue
        target = path.parent / "Bots" / path.name
        if target.exists():
            continue
        if not dry:
            target.parent.mkdir(exist_ok=True)
            path.rename(target)
            fortnite.journal(f"CLIP BOT rangé : {target.relative_to(movies)}")
        moves.append((path, target))
    return moves
