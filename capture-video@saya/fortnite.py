"""Clips automatiques Fortnite, façon Medal.

Sources (lecture seule, rien ne touche au jeu : sans risque pour EAC) :
- le replay que Fortnite enregistre pendant la partie (Saved/Demos/*.replay) :
  chaque élimination y est datée, avec la victime et le tueur ;
- FortniteGame.log : mort et top 1 dès qu'ils arrivent, et l'identifiant du joueur local.

Regroupement : le clip va de AVANT secondes avant le premier événement à APRES secondes après
le dernier. Deux événements séparés de moins de FUSION secondes vont dans le même clip (sinon
les deux clips se chevaucheraient) ; un nouvel événement relance donc l'attente.
"""
import collections
import datetime
import json
import os
from pathlib import Path
import re
import struct
import threading
import time
import urllib.parse
import urllib.request

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

AVANT = 30.0
APRES = 15.0
# Écart maximal entre deux actions d'un même clip : au-delà, leurs clips ne se toucheraient pas.
FUSION = APRES     # 15 s sans action = clip validé (Saya, 2026-12-17)
# Le replay arrive parfois avec un peu de retard sur l'action.
MARGE = 3.0
# Tampon du mode Fortnite (s) ; un clip ne dépasse jamais 4 min 30 pour toujours tenir dedans.
TAMPON = 300
CLIP_MAX = TAMPON - 30.0

SAVED = (Path.home() / "Games/Heroic/Prefixes/Fortnite/drive_c/users/steamuser"
         / "AppData/Local/FortniteGame/Saved")
MAGIC = 0x1CA2E27F
LOCAL_ID = re.compile(rb"Authority \(Local\): MCP:\d+ \(([0-9a-f]{32})\)")
LOG_TIME = re.compile(rb"^\[(\d{4})\.(\d\d)\.(\d\d)-(\d\d)\.(\d\d)\.(\d\d):(\d{3})\]")
LOG_DEATH = b"leaf-most node [FortEliminationScreen"
LOG_VICTORY = (b"GetLocalPlayerHasWinningPlacement 1", b"leaf-most node [VictoryScreen")
LOG_MATCH_START = b"NewPhase = EAthenaGamePhase::Warmup"
LOG_BUS = b"NewPhase = EAthenaGamePhase::Aircraft"
# Mode Immuable (BrightCalm, 2026-12-18) : la partie suivante de la série se rejoint en cours, sans
# échauffement ni bus. Le joueur est en jeu dès ce passage direct Setup -> SafeZones.
LOG_JOIN_IN_PROGRESS = b"OldPhase = EAthenaGamePhase::Setup. NewPhase = EAthenaGamePhase::SafeZones"
# Victoire Immuable : pas de VictoryScreen. La séquence de victoire démarre ~13 s après la fin du match,
# en jeu, avant tout écran de choix (continuer / pause) ; la victoire est datée à la fin du match.
LOG_VICTORY_FLOW = b"Victory flow started"
LOG_END_GAME = b"end game, not leaving session"
# Skin porté (2026-12-18) : « Local Player <nom> loadout changed: » puis la ligne du personnage.
# <nom> = soi en partie, PlayerPawn_… dans le salon ; un autre nom = joueur regardé après sa mort.
LOG_LOADOUT = re.compile(rb"Local Player (.+?) loadout changed:")
LOG_CHARACTER = re.compile(rb"\[LoadoutSlot\.Character\]=AthenaCharacter:([A-Za-z0-9_]+)")
LOG_OWN_NAME = re.compile(rb"LogFortCosmeticLoadoutSubsystem: [0-9a-f]+ for (.+?)(?: early out|\r?$)")
# Format des logs jusqu'au 12-17 (absent depuis une mise à jour du jeu) : le membre LOCAL du groupe = soi.
LOG_LOCAL_SKIN = re.compile(
    rb"UFortLocalPartyMember::UpdateMemberRepDataWithMpLoadout - publishing character AthenaCharacter:([A-Za-z0-9_]+)")
SKINS = Path.home() / ".local/state/capture-video-saya/skins.json"
# Kill en direct (vérifié sur 92 parties, 2026-12-17) : en non classé, cette ligne sort à l'instant de chaque
# élimination faite par le joueur (0 fausse alerte en jeu) ; en classé elle n'existe pas et la sauvegarde
# du cache Epic suit les kills (16/17) mais aussi d'autres choses : kill probable, confirmé par le replay.
LOG_KILL = b"Playlist Not ranked mode"
LOG_KILL_RANKED = b"Saving Access Cache reason: Dirty"
LOG_PRESENCE = b"RichText=[Battle Royale"
LOG_LEAVE = (b"leaving session", b"end game, not leaving session")
JOURNAL = Path.home() / ".local/state/capture-video-saya/fortnite-clips.log"


def hms(when):
    return datetime.datetime.fromtimestamp(when).strftime("%H:%M:%S.%f")[:-3]


def journal(text):
    """Journal lisible : une ligne horodatée par décision du détecteur."""
    try:
        JOURNAL.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        with JOURNAL.open("a") as handle:
            handle.write(f"{hms(time.time())} {text}\n")
    except OSError:
        pass


class _Reader:
    def __init__(self, data, pos=0):
        self.d, self.p = data, pos

    def take(self, fmt):
        value = struct.unpack_from(fmt, self.d, self.p)[0]
        self.p += struct.calcsize(fmt)
        return value

    def raw(self, size):
        if size < 0 or self.p + size > len(self.d):
            raise ValueError("bloc tronqué")
        value = self.d[self.p:self.p + size]
        self.p += size
        return value

    def fstring(self):
        size = self.take("<i")
        if size < 0:
            return self.raw(-size * 2).decode("utf-16-le", "replace").rstrip("\0")
        return self.raw(size).decode("latin-1").rstrip("\0")


class ReplayFile:
    """Lit un replay Fortnite au fur et à mesure qu'il grossit."""

    def __init__(self, path):
        self.path = path
        self.key = None
        self.start = None       # heure murale (epoch) du temps 0 du replay
        self.pos = None         # fin de l'en-tête : début des blocs
        self.size = -1
        self.ids = set()        # identifiants des événements déjà lus
        self.seen = set()
        self.placement = None
        self.players = set()    # everyone seen in an elimination (bots.py)
        self.kills = []         # (epoch, victim) of the local player's kills (bots.py)

    def _header(self, data):
        r = _Reader(data)
        if r.take("<I") != MAGIC:
            raise ValueError("pas un replay Fortnite")
        version = r.take("<I")
        if version >= 7:
            for _ in range(r.take("<i")):
                r.raw(20)
        r.take("<i"), r.take("<I"), r.take("<I")
        r.fstring()
        r.take("<I")
        ticks = r.take("<q") if version >= 3 else 0
        if version >= 2:
            r.take("<I")
        key = b""
        if version >= 6 and r.take("<I"):
            key = r.raw(r.take("<i"))
        # L'horodatage du replay est en heure locale (vérifié contre le log le 2026-12-17).
        local = datetime.datetime(1, 1, 1) + datetime.timedelta(microseconds=ticks // 10)
        self.start = local.timestamp()
        self.key = key
        self.pos = r.p

    def poll(self, me):
        """Renvoie les nouveaux événements [(epoch, type)] ; type = kill, knock, death, victory.

        Pendant la partie, Fortnite agrandit le bloc de données en cours et réécrit sa taille après coup :
        on relit donc tous les blocs à chaque croissance du fichier (quelques Mo), sans garder de position.
        """
        size = os.path.getsize(self.path)
        if size == self.size:
            return []
        with open(self.path, "rb") as handle:
            data = handle.read()
        if len(data) < 64:
            return []       # fichier tout juste créé
        if self.pos is None:
            self._header(data)
        self.size = len(data)
        found = []
        pos = self.pos
        while pos + 8 <= len(data):
            ctype, chunk = struct.unpack_from("<Ii", data, pos)
            begin = pos + 8
            if chunk < 0 or begin + chunk > len(data):
                break       # bloc en cours d'écriture
            pos = begin + chunk
            if ctype != 3:
                continue
            try:
                found += self._event(data[begin:begin + chunk], me)
            except (ValueError, struct.error):
                continue
        return found

    def _event(self, chunk, me):
        r = _Reader(chunk)
        ident = r.fstring()
        if ident in self.ids:
            return []
        group, meta = r.fstring(), r.fstring()
        start_ms = r.take("<I")
        r.take("<I")
        blob = r.raw(r.take("<i"))
        # Un événement n'est marqué « lu » que complet : Fortnite réserve le bloc puis le remplit,
        # un bloc lu trop tôt (octets vides) est relu à la croissance suivante du fichier.
        # (18/12 04h38 : classement lu à moitié écrit = « Top 3497946323 », le vrai était Top 41.)
        if self.key and len(blob) % 16 == 0:
            decryptor = Cipher(algorithms.AES(self.key), modes.ECB()).decryptor()
            blob = decryptor.update(blob) + decryptor.finalize()
        when = self.start + start_ms / 1000
        if group == "AthenaReplayBrowserEvents" and meta == "AthenaMatchTeamStats":
            # 12 octets : 0, place, nombre de joueurs (0 dans certains modes) ; puis le remplissage AES 04 04 04 04.
            if len(blob) != 16 or blob[12:] != b"\x04" * 4:
                return []
            place, total = struct.unpack_from("<II", blob, 4)
            if not 1 <= place <= (total or 200) <= 200:
                return []
            self.ids.add(ident)
            self.placement = place
            return [(when, "victory")] if place == 1 else []
        if group != "playerElim":
            self.ids.add(ident)
            return []
        # Disposition observée (version 10) : 0x11 0x10 + victime, 0x11 0x10 + tueur, arme, knock.
        if len(blob) < 203 or blob[165:167] != b"\x11\x10" or blob[183:185] != b"\x11\x10":
            return []
        self.ids.add(ident)
        victim, killer, knocked = blob[167:183], blob[185:201], blob[202] == 1
        mark = (victim, knocked)
        if mark in self.seen:
            return []
        self.seen.add(mark)
        self.players |= {victim, killer}
        if victim == me:
            return [] if knocked else [(when, "death")]
        if killer == me:
            if not knocked:
                self.kills.append((when, victim))
            return [(when, "knock" if knocked else "kill")]
        return []


class LogFile:
    """Suit FortniteGame.log (le jeu le recrée à chaque lancement)."""

    def __init__(self, path):
        self.path = path
        self.inode = None
        self.pos = 0
        self.rest = b""
        self.me = None
        self.active = False     # entre le bus (ou l'arrivée en cours de partie) et sa mort / son top 1 / la fin
        self.ranked = None
        self.end_game = None    # heure de la dernière fin de match, pour dater une victoire Immuable
        self.joined = None      # heure d'arrivée dans une partie rejointe en cours
        self.name = None        # pseudo du joueur local
        self.skin = None        # identifiant du skin porté (ex. character_dryerpawn)
        self._mine = False      # la prochaine ligne de personnage est celle du joueur local

    def poll(self):
        try:
            info = self.path.stat()
        except FileNotFoundError:
            return []
        if info.st_ino != self.inode or info.st_size < self.pos:
            # Nouveau fichier : on cherche l'identifiant, sans rejouer le passé.
            self.inode, self.pos, self.rest = info.st_ino, 0, b""
            fresh = True
        else:
            fresh = False
        with open(self.path, "rb") as handle:
            handle.seek(self.pos)
            data = handle.read()
        self.pos += len(data)
        lines = (self.rest + data).split(b"\n")
        self.rest = lines.pop()
        events = []
        for line in lines:
            if self.me is None or LOCAL_ID.search(line):
                found = LOCAL_ID.search(line)
                if found:
                    self.me = bytes.fromhex(found.group(1).decode())
            self._loadout(line)     # aussi sur le passé : le skin a été choisi avant le lancement du tampon
            if fresh:
                continue
            if LOG_PRESENCE in line:
                if b" Unranked " in line:
                    self.ranked = False
                elif b" Ranked " in line:
                    self.ranked = True
            kind = None
            when = None
            if LOG_DEATH in line:
                kind = "death"
                self.active = False
            elif any(term in line for term in LOG_VICTORY):
                kind = "victory"
                self.active = False
            elif LOG_VICTORY_FLOW in line:
                kind = "victory"
                when, self.end_game = self.end_game, None
                self.active = False
            elif LOG_MATCH_START in line:
                kind = "match"
                self.active, self.ranked, self.joined = False, None, None
            elif LOG_JOIN_IN_PROGRESS in line:
                kind = "match"
                self.active, self.ranked = True, None
                self.joined = _log_time(line)
            elif LOG_BUS in line:
                self.active = True
            elif any(term in line for term in LOG_LEAVE):
                self.active = False
                if LOG_END_GAME in line:
                    self.end_game = _log_time(line)
            elif self.active and LOG_KILL in line:
                # Cette ligne sort aussi ~2-6 s après le chargement d'une partie : hors partie rejointe on
                # n'est pas encore actif (pas de bus), en partie rejointe on l'écarte (15 s après l'arrivée).
                stamp = _log_time(line)
                if self.joined is not None and stamp is not None and stamp - self.joined < 15:
                    self.joined = None
                else:
                    kind = "kill"
                    self.joined = None
                self.ranked = False
            elif self.active and self.ranked and LOG_KILL_RANKED in line:
                kind = "kill?"
            if kind:
                events.append((when or _log_time(line) or time.time(), kind))
        return events

    def _loadout(self, line):
        found = LOG_LOCAL_SKIN.search(line)
        if found:
            self.skin = found.group(1).decode().lower()
            return
        found = LOG_OWN_NAME.search(line)
        if found:
            # Le 1er pseudo lu (connexion) est le sien ; ensuite la ligne sort aussi pour les amis du groupe.
            if self.name is None:
                self.name = found.group(1).strip()
            return
        found = LOG_LOADOUT.search(line)
        if found:
            who = found.group(1)
            self._mine = who.startswith(b"PlayerPawn_") or self.name is None or who == self.name
            return
        found = LOG_CHARACTER.search(line)
        if found:
            if self._mine:
                self.skin = found.group(1).decode().lower()
            self._mine = False


_skin_names = {}


def skin_name(skin):
    """Nom français du skin (fortnite-api.com, seul l'identifiant du skin est envoyé), mis en cache."""
    if not skin:
        return "skin inconnu"
    if skin in _skin_names:
        return _skin_names[skin]
    try:
        cache = json.loads(SKINS.read_text())
    except (OSError, ValueError):
        cache = {}
    name = cache.get(skin)
    if name is None:
        try:
            request = urllib.request.Request(
                f"https://fortnite-api.com/v2/cosmetics/br/{urllib.parse.quote(skin)}?language=fr",
                headers={"User-Agent": "capture-video"})
            with urllib.request.urlopen(request, timeout=4) as answer:
                name = json.load(answer)["data"]["name"]
            cache[skin] = name
            SKINS.parent.mkdir(parents=True, exist_ok=True)
            SKINS.write_text(json.dumps(cache, ensure_ascii=False, indent=1))
        except (OSError, ValueError, KeyError, TypeError) as error:
            journal(f"SKIN {skin} : nom introuvable ({error!r}), nom de code utilisé")
            raw = re.sub(r"^(character_|cid_(a_)?\d+_athena_commando_[mf]_)", "", skin)
            name = raw.replace("_", " ").title()
    name = re.sub(r'[/\\:*?"<>|]', "-", name).strip() or "skin inconnu"
    _skin_names[skin] = name
    return name


def _log_time(line):
    found = LOG_TIME.match(line)
    if not found:
        return None
    y, mo, d, h, mi, s, ms = (int(x) for x in found.groups())
    # Les heures du log Fortnite sont en UTC.
    return datetime.datetime(y, mo, d, h, mi, s, ms * 1000, tzinfo=datetime.timezone.utc).timestamp()


class Grouper:
    """Regroupe les événements proches en un seul clip.

    Comme Medal : le clip est écrit dès la première action (version « direct », jusqu'à maintenant),
    réécrit à chaque nouvelle action du groupe, puis une dernière fois quand le groupe se ferme
    (30 s avant la première action, 15 s après la dernière). Chaque version remplace la précédente.

    Un kill vu dans le log (direct) puis dans le replay (10-20 s plus tard) ne compte qu'une fois.
    Un kill probable (classé) non confirmé par le replay est oublié à la fermeture.
    """

    def __init__(self):
        self.group = None
        self.count = 0
        self.recent = []    # événements des clips déjà validés (rapprochement avec le replay)

    def add(self, when, kind, source="log", match=None):
        """Renvoie la liste des clips à écrire : fermeture du groupe précédent, puis nouvelle version."""
        ready = []
        g = self.group
        if g and (when - _last(g) > FUSION or when + APRES - _first(g) + AVANT > CLIP_MAX):
            ready.append(self._close())     # série finie, ou trop longue pour le tampon : nouveau clip
        if kind == "kill" and source == "replay":
            # Même kill déjà vu dans le log ? (le log le donne ~1 s plus tôt, la sauvegarde du cache jusqu'à ~6 s plus tard)
            # Cherché aussi dans les clips déjà validés : le replay arrive 10-20 s après.
            pool = self.recent + (self.group["events"] if self.group else [])
            near = [e for e in pool if e["kind"] in ("kill", "kill?") and not e["replay"]
                    and -8 < e["when"] - when < 8]
            if near:
                hit = min(near, key=lambda e: abs(e["when"] - when))
                hit.update(kind="kill", replay=True)
                return ready
        if kind in ("death", "victory") and any(
                e["kind"] == kind and abs(e["when"] - when) < 60
                for e in self.recent + (self.group["events"] if self.group else [])):
            return ready    # le log répète ces lignes pendant ~20 s : une seule fois
        if self.group is None:
            self.count += 1
            self.group = {"id": self.count, "events": [], "match": match or {}}
        g = self.group
        g["events"].append({"when": when, "kind": kind, "replay": source == "replay"})
        ready.append(self._clip(g, final=False))
        return ready

    def due(self, now):
        g = self.group
        if not g:
            return None
        if now >= _last(g) + APRES:
            return self._close()
        return None

    def _clip(self, g, final):
        events = g["events"]
        if not events:
            return {"id": g["id"], "final": True, "delete": True, "label": "kill non confirmé",
                    "start": 0, "end": 0}
        first = min(e["when"] for e in events)
        last = max(e["when"] for e in events)
        match = g.get("match") or {}
        return {"id": g["id"], "start": first - AVANT, "end": last + APRES, "label": label(events),
                "final": final, "counts": counts(events),
                "match": match.get("start", first), "skin": match.get("skin") or "skin inconnu"}

    def _close(self):
        g, self.group = self.group, None
        self.recent = [e for e in self.recent if e["when"] > _last(g) - 60] + g["events"]
        clip = self._clip(g, final=True)
        if clip.get("delete"):
            journal("GROUPE FERMÉ sans kill confirmé : clip supprimé")
        else:
            journal(f"GROUPE FERMÉ {clip['label']} : clip {hms(clip['start'])} -> {hms(clip['end'])} "
                    f"({clip['end'] - clip['start']:.1f} s)")
        return clip


def _last(g):
    return max(e["when"] for e in g["events"])


def _first(g):
    return min(e["when"] for e in g["events"])


def counts(events):
    count = collections.Counter("kill" if e["kind"] == "kill?" else e["kind"] for e in events)
    return {"kill": count["kill"], "knock": count["knock"], "victory": count["victory"], "death": count["death"]}


def label(events):
    g = counts(events)
    parts = []
    if g["kill"]:
        parts.append(f"{g['kill']} kill" + ("s" if g["kill"] > 1 else ""))
    if g["knock"]:
        parts.append(f"{g['knock']} knock" + ("s" if g["knock"] > 1 else ""))
    if g["victory"]:
        parts.append("TOP 1")
    if g["death"]:
        parts.append("mort")
    return " + ".join(parts) or "clip"


class Watcher(threading.Thread):
    """Surveille Fortnite et appelle on_clip(id, start, end, label, final) pour chaque version d'un clip."""

    def __init__(self, on_clip, saved=SAVED):
        super().__init__(daemon=True, name="fortnite-clips")
        self.on_clip = on_clip
        self.saved = saved
        self.stop = threading.Event()
        self.log = LogFile(saved / "Logs/FortniteGame.log")
        self.grouper = Grouper()
        self.replay = None
        self.started = time.time()
        self.match = None   # partie en cours : début, skin, classement (pour ranger les clips)

    def _replay(self):
        try:
            files = sorted((self.saved / "Demos").glob("*.replay"), key=lambda p: p.stat().st_mtime)
        except OSError:
            return None
        if not files:
            return None
        newest = files[-1]
        # Seulement une partie jouée pendant que le tampon tourne.
        if newest.stat().st_mtime < self.started - 5:
            return None
        if self.replay is None or self.replay.path != newest:
            self.replay = ReplayFile(newest)
            journal(f"REPLAY suivi : {newest.name}")
        return self.replay

    def step(self, now=None):
        seen = time.time() if now is None else now
        had_id = self.log.me is not None
        events = [(when, kind, "log") for when, kind in self.log.poll()]
        me = self.log.me
        if me and not had_id:
            journal(f"IDENTIFIANT joueur lu dans le log : {me.hex()}")
        replay = self._replay()
        if replay and me:
            try:
                events += [(when, kind, "replay") for when, kind in replay.poll(me)]
            except (OSError, ValueError, struct.error) as error:
                journal(f"ERREUR lecture replay : {error!r}")
        for when, kind, source in sorted(events):
            if kind == "match":
                journal(f"PARTIE lancée (log) à {hms(when)}")
                self.on_clip(fin=True)  # partie précédente quittée sans mort ni top 1 : son résumé part
                self.match = {"start": when, "skin": None, "placement": None}
                self._skin()
                continue
            if when < self.started:
                continue
            if self.match is None:      # tampon lancé en pleine partie : la partie commence ici
                self.match = {"start": when, "skin": None, "placement": None}
            self._skin()
            journal(f"ÉVÉNEMENT {kind} ({source}) à {hms(when)}, vu avec {seen - when:+.1f} s de retard")
            for clip in self.grouper.add(when, kind, source, self.match):
                self.on_clip(**clip)
            if kind == "victory":
                self._placement(1)
        # Classement final lu dans le replay de cette partie (pas celui de la partie d'avant).
        if (replay and replay.placement and self.match and replay.start
                and replay.start >= self.match["start"] - 5):
            self._placement(replay.placement)
        ready = self.grouper.due(now or time.time())
        if ready:
            self.on_clip(**ready)

    def _skin(self):
        if self.match and not self.match["skin"] and self.log.skin:
            self.match["skin"] = skin_name(self.log.skin)
            journal(f"SKIN de la partie : {self.match['skin']} ({self.log.skin})")

    def _placement(self, place):
        if self.match and self.match["placement"] != place:
            self.match["placement"] = place
            journal(f"CLASSEMENT de la partie : Top {place}")
            self.on_clip(placement=place, match=self.match["start"])

    def run(self):
        journal(f"DÉTECTEUR démarré (avant {AVANT:.0f} s, après {APRES:.0f} s, fusion {FUSION:.0f} s)")
        while not self.stop.wait(1.0):
            try:
                self.step()
            except Exception as error:  # le tampon doit continuer quoi qu'il arrive
                print(f"fortnite-clips: {error!r}", flush=True)
                journal(f"ERREUR détecteur : {error!r}")
        journal("DÉTECTEUR arrêté")
