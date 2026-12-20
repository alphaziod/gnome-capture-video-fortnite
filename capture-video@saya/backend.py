import datetime
import fcntl
import json
import math
import os
from pathlib import Path
import queue
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time

import bots
import fortnite
import obsmoteur


ROOT = Path(__file__).resolve().parent
GSR = ROOT / "gpu-screen-recorder"      # bundled copy if there is one, otherwise the system package
if not GSR.exists():
    GSR = Path("/usr/bin/gpu-screen-recorder")
RUNTIME = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"))


def notify(title, message, urgent=False):
    command = ["/usr/bin/notify-send", "--app-name=Capture vidéo"]
    if urgent:
        command.append("--urgency=critical")    # visible même par-dessus le jeu plein écran
    try:
        subprocess.run(command + ["--", title, message], check=False, timeout=3)
    except (OSError, subprocess.SubprocessError):
        pass


# Délai sans image avant l'alerte : une restauration du portail prend ~0,01 s, un choix à la main quelques s.
SANS_IMAGE = 20
# Window picker cancelled: a stray key or click in the game can close it at once (2026-12-19, 1 s after opening).
CANCEL_FAST = 5     # cancelled sooner than this = accident, ask again; later = the user's choice, respected
PICKER_TRIES = 3
FLUX_PERDU = 10     # flux PipeWire du jeu en pause depuis N s = fenêtre fermée ou plantée


def is_black(path):
    """Vrai si toutes les images clés du clip sont noires (capture sans image)."""
    result = subprocess.run(
        ["/usr/bin/ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-skip_frame", "nokey",
         "-i", str(path), "-map", "0:v:0",
         "-vf", "signalstats,metadata=print:key=lavfi.signalstats.YAVG:file=-", "-f", "null", "-"],
        capture_output=True, text=True, timeout=60)
    values = [float(line.split("=", 1)[1]) for line in result.stdout.splitlines()
              if line.startswith("lavfi.signalstats.YAVG=")]
    return bool(values) and max(values) < 20


def set_status(directory, status):
    pending = directory / "status.tmp"
    pending.write_text(status)
    pending.replace(directory / "status")


def consume(path):
    try:
        path.unlink()
    except FileNotFoundError:
        return False
    return True


def replay(socket_path, duration):
    request = {"id": 1, "name": "save-replay", "data": {"seconds": duration}}
    with socket.socket(socket.AF_UNIX) as control:
        control.settimeout(25)
        control.connect(str(socket_path))
        control.sendall((json.dumps(request) + "\n").encode())
        with control.makefile("r") as replies:
            reply = json.loads(replies.readline(65536))
    if reply.get("result") != "ok" or not isinstance(reply.get("data"), str):
        raise RuntimeError(str(reply.get("data") or "Le tampon ne contient pas encore d’images."))
    return Path(reply["data"])


PRESETS = {"1440-medium", "1440-max", "1080-medium", "1080-max"}
FRAMES = {"scale", "crop"}


def profile(preset, frame):
    """Capture à la taille du profil : sauvegarde et clips = découpe sans conversion (comme Medal)."""
    small = preset.startswith("1080")
    crop = small and frame == "crop"
    # Capture directe à la taille finale : un clip n'est qu'une découpe du tampon, jamais converti.
    capture = (1920, 1080) if small and not crop else (2560, 1440)
    best = preset.endswith("max")
    if capture == (2560, 1440):
        bitrate = 45000 if best else 14000
    else:
        bitrate = 25000 if best else 9000
    return {"capture": capture, "output": (1920, 1080) if small else (2560, 1440),
            "crop": crop, "best": best, "bitrate": bitrate,
            # Échelle AV1 VAAPI 0-255 (plus bas = meilleur). « -qp » est ignoré par av1_vaapi.
            "quality": 40 if best else 90}


# Mode auto (Fortnite) : le choix d'écran du portail est mémorisé, la fenêtre n'apparaît qu'une fois.
AUTO_TOKEN = Path.home() / ".local/state/capture-video-saya/portal-token-auto"


def encoder_args(output, directory, mode, duration, prof, persist=False):
    width, height = prof["capture"]
    source = f"portal;width={width};height={height}"
    args = ["/usr/bin/stdbuf", "-oL", "-eL", str(GSR),
            "-w", source, "-s", f"{width}x{height}", "-f", "60", "-fm", "cfr",
            "-encoder", "gpu", "-fallback-cpu-encoding", "no", "-k", "av1", "-c", "mkv",
            "-a", "default_output", "-a", "default_input", "-ac", "aac", "-ab", "192",
            "-restore-portal-session", "yes" if persist else "no",
            "-portal-session-token-filepath", str(AUTO_TOKEN if persist else directory / "portal-token"),
            "-ipc", str(directory / "gsr.sock"), "-o", str(output)]
    if mode == "buffer":
        seconds = max(2, duration)
        # Keep the encoded replay within roughly 16 GiB, including both audio streams.
        bitrate = min(prof["bitrate"], (16 * 1024**3 * 8 // seconds // 1000) - 384)
        args += ["-r", str(seconds), "-bm", "cbr", "-q", str(bitrate),
                 "-replay-storage", "ram", "-restart-replay-on-save", "no"]
    else:
        args += ["-q", "ultra" if prof["best"] else "high"]
    return args


def publish(raw, movies, mode, prof, title=None):
    prefix = "Replay" if mode == "buffer" else "Capture"
    date = datetime.datetime.now().strftime("%Y-%m-%d %H-%M-%S-%f")[:-3]
    target = movies / (f"{prefix} {date}.mkv" if title is None else f"{title}.mkv")
    partial = raw.with_name(raw.stem + ".finalizing.mkv")
    try:
        metadata = json.loads(subprocess.check_output(
            ["/usr/bin/ffprobe", "-v", "error", "-show_streams", "-of", "json", str(raw)],
            text=True, timeout=8,
        ))
        video = next(item for item in metadata["streams"] if item["codec_type"] == "video")
        audio_tracks = [item for item in metadata["streams"] if item["codec_type"] == "audio"]
        if len(audio_tracks) != 2:
            raise RuntimeError("Le fichier contient moins de deux pistes audio.")
        args = ["/usr/bin/ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error"]
        width, height = prof["output"]
        copy = (video["width"], video["height"]) == (width, height) and not prof["crop"]
        # Même format d'image (16:9) : tout se fait sur la carte graphique (lecture, réduction, encodage),
        # ~2× plus rapide que lanczos au processeur pour une qualité quasi égale (SSIM 0,990 contre 0,992).
        gpu = not copy and not prof["crop"] and video["width"] * height == video["height"] * width
        if gpu:
            args += ["-hwaccel", "vaapi", "-hwaccel_device", "/dev/dri/renderD128", "-hwaccel_output_format", "vaapi"]
        elif not copy:
            args += ["-vaapi_device", "/dev/dri/renderD128"]
        args += ["-i", str(raw), "-map", "0:v:0", "-map", "0:a", "-c:a", "copy"]
        if copy:
            args += ["-c:v", "copy"]
        elif gpu:
            args += ["-vf", f"scale_vaapi=w={width}:h={height}:mode=hq:format=nv12",
                     "-c:v", "av1_vaapi", "-rc_mode", "CQP", "-global_quality", str(prof["quality"])]
        else:
            # Recadrage centré sans mise à l'échelle, puis cadre noir si la source est plus petite.
            crop = f"crop=min(iw\\,{width}):min(ih\\,{height})," if prof["crop"] else ""
            args += ["-vf", f"{crop}scale={width}:{height}:flags=lanczos:force_original_aspect_ratio=decrease:force_divisible_by=2,"
                            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,format=nv12,hwupload",
                     "-c:v", "av1_vaapi", "-rc_mode", "CQP", "-global_quality", str(prof["quality"])]
        args += ["-metadata:s:a:0", "title=Son système", "-metadata:s:a:1", "title=Micro", str(partial)]
        subprocess.run(args, check=True, timeout=1200)
        os.replace(partial, target)
        raw.unlink()
    except (OSError, KeyError, ValueError, StopIteration, RuntimeError, subprocess.SubprocessError) as error:
        consume(partial)
        target = target.with_name(target.stem + " - original.mkv")
        os.replace(raw, target)
        notify("Fichier original conservé", str(error))
    else:
        if title is None:
            notify("Replay enregistré" if mode == "buffer" else "Enregistrement terminé", target.name)
    return target


def media_duration(path):
    return float(subprocess.check_output(
        ["/usr/bin/ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        text=True, timeout=8).strip())


def resume_partie(partie):
    """Une seule notification par partie (Saya, 2026-12-18 : une par clip = beaucoup trop)."""
    if not partie:
        return
    total = {k: sum(c[k] for c in partie.values()) for k in ("kill", "knock", "victory", "death")}
    parts = []
    if total["kill"]:
        parts.append(f"{total['kill']} kill" + ("s" if total["kill"] > 1 else ""))
    if total["knock"]:
        parts.append(f"{total['knock']} knock" + ("s" if total["knock"] > 1 else ""))
    if total["victory"]:
        parts.append("TOP 1")
    elif total["death"]:
        parts.append("mort")
    n = len(partie)
    notify("Fin de partie : " + (" + ".join(parts) or "clips"),
           f"{n} clip{'s' if n > 1 else ''} dans Vidéos/Fortnite/{datetime.date.today().isoformat()}")
    fortnite.journal(f"RÉSUMÉ partie : {' + '.join(parts) or 'clips'}, {n} clip(s)")
    partie.clear()


def match_folder(movies, clip, matches):
    """Vidéos/Fortnite/<jour>/Partie N - HHhMM - <skin>[ - Top N] (Saya, 2026-12-18), créé au 1er clip."""
    key = clip["match"]
    info = matches.setdefault(key, {"path": None, "placement": None})
    if info["path"] is None:
        begin = datetime.datetime.fromtimestamp(key)
        day = movies / "Fortnite" / begin.strftime("%Y-%m-%d")
        day.mkdir(parents=True, exist_ok=True)
        number = 1 + sum(1 for p in day.iterdir() if p.is_dir() and p.name.startswith("Partie "))
        info["base"] = f"Partie {number} - {begin:%Hh%M} - {clip['skin']}"
        place = f" - Top {info['placement']}" if info["placement"] else ""
        info["path"] = day / (info["base"] + place)
        info["path"].mkdir(exist_ok=True)
        fortnite.journal(f"DOSSIER de partie : {info['path'].relative_to(movies)}")
    return info["path"]


def match_placement(movies, clip, matches, written):
    """Ajoute « Top N » au dossier de la partie dès que le classement est connu."""
    info = matches.setdefault(clip["match"], {"path": None, "placement": None})
    info["placement"] = clip["placement"]
    old = info["path"]
    if old is None:
        return      # pas encore de clip : le dossier sera créé avec le classement
    new = old.with_name(f"{info['base']} - Top {clip['placement']}")
    if new == old:
        return
    old.rename(new)
    info["path"] = new
    for ident, path in written.items():
        if path.parent == old:
            written[ident] = new / path.name
    fortnite.journal(f"DOSSIER renommé : {new.relative_to(movies)}")


def fortnite_clip(grab, pending, movies, duration, prof, clip, written, partie, matches):
    """Sauvegarde [début, fin] d'une action Fortnite depuis le tampon, puis coupe sans réencoder.

    Version directe (final=False) : coupée jusqu'à maintenant, sans attendre la suite.
    written[id] = fichier de la version précédente du même clip, remplacé par la nouvelle.
    """
    if clip.get("delete"):
        old = written.pop(clip["id"], None)
        if old is not None:
            old.unlink(missing_ok=True)
            fortnite.journal(f"CLIP SUPPRIMÉ {old.name} : kill probable non confirmé par le replay")
        partie.pop(clip["id"], None)
        return
    saved_at = time.time()
    start = clip["start"]
    end = clip["end"] if clip["final"] else min(clip["end"], saved_at)
    seconds = min(duration, math.ceil(saved_at - start) + 2)
    raw = grab(seconds)
    if raw.parent != pending or not raw.is_file():
        raise RuntimeError("Le fichier du replay est introuvable.")
    begin = max(0.0, start - (saved_at - media_duration(raw)))
    cut = raw.with_name(raw.stem + ".clip.mkv")
    try:
        # Coupe au keyframe précédent : le clip commence au plus 2 s plus tôt.
        subprocess.run(["/usr/bin/ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
                        "-ss", f"{begin:.3f}", "-i", str(raw), "-t", f"{end - start:.3f}",
                        "-map", "0", "-c", "copy", str(cut)], check=True, timeout=120)
        raw.unlink()
    except (OSError, subprocess.SubprocessError):
        consume(cut)
        cut = raw
    folder = match_folder(movies, clip, matches)
    stamp = datetime.datetime.fromtimestamp(start + fortnite.AVANT).strftime("%Hh%Mm%S")
    title = f"{stamp} - {clip['skin']} - {clip['label']}"
    old = written.get(clip["id"])
    target = publish(cut, folder, "buffer", prof, title=title)
    if old is not None and old != target:
        old.unlink(missing_ok=True)     # ancienne version (libellé différent, ex. 1 kill → 2 kills)
    written[clip["id"]] = target
    try:
        length = f"{media_duration(target):.1f} s"
    except (OSError, ValueError, subprocess.SubprocessError):
        length = "durée illisible"
    kind = "FINAL" if clip["final"] else ("DIRECT" if old is None else "MIS À JOUR")
    fortnite.journal(f"CLIP {kind} {target.name} : tampon {seconds} s demandées, coupe à +{begin:.1f} s, "
                     f"fichier {length}, écrit {time.time() - end:+.1f} s après sa fin")
    partie[clip["id"]] = clip["counts"]
    if clip["final"] and (clip["counts"]["death"] or clip["counts"]["victory"]):
        resume_partie(partie)   # mort ou top 1 : la partie est finie


def read_bots(clips):
    """Decode new replays in the background (~1 s each), then ask the main loop to move the clips."""
    def work():
        try:
            clips.put({"bots": bots.update()})
        except Exception as error:
            fortnite.journal(f"ERREUR lecture des bots : {error!r}")
    threading.Thread(target=work, daemon=True, name="bots").start()


def sort_bots(movies, current=None, state=None):
    """Bot clips go to <match>/Bots (Saya, 2026-12-19). Never worth breaking the buffer for."""
    try:
        bots.sort_clips(movies, skip=current, state=state)
    except Exception as error:
        fortnite.journal(f"ERREUR tri des bots : {error!r}")


def stop_encoder(process):
    if process.poll() is None:
        process.send_signal(signal.SIGINT)
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def capture(directory, mode, duration, prof, persist=False):
    movies = Path(subprocess.check_output(["/usr/bin/xdg-user-dir", "VIDEOS"], text=True, timeout=4).strip())
    if not movies.is_dir():
        raise RuntimeError("Le dossier Vidéos est introuvable.")
    pending = Path(tempfile.mkdtemp(prefix=".capture-video-", dir=movies))
    output = pending if mode == "buffer" else pending / "recording.mkv"
    log_path = Path.home() / ".local/state/capture-video-saya/recorder.log"
    log_path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    ipc = directory / "gsr.sock"
    set_status(directory, "selecting")
    ready = False
    requested_stop = False
    clips = queue.Queue()
    written = {}    # clip Fortnite → fichier de sa dernière version
    partie = {}     # clips de la partie en cours → compteurs, pour le résumé de fin de partie
    matches = {}    # début de partie → dossier de la partie et classement
    current = None  # name of the clip still being rewritten, not to be moved
    watcher = None
    # Clips Fortnite automatiques : toujours actifs quand le tampon tourne (sans effet hors Fortnite).
    if mode == "buffer":
        watcher = fortnite.Watcher(lambda **clip: clips.put(clip))
    try:
        with log_path.open("w") as log, log_path.open(errors="replace") as progress:
            # Tampon Fortnite : moteur OBS invisible (réduction propre en direct, encodage carte graphique).
            control = directory / "obs"
            if persist:
                control.mkdir(exist_ok=True)
                encoder = obsmoteur.start(control, pending, duration, prof, log)
                grab = lambda seconds: obsmoteur.save(control)
                obs_log = []

                def picker_cancelled():
                    return "denied or cancelled" in "".join(obs_log)

                def is_ready():
                    # Prêt = OBS tamponne ET reçoit l'image du jeu (flux PipeWire « streaming »).
                    # Sans ce flux, le tampon tourne quand même mais n'enregistre que du noir.
                    chunk = progress.read()
                    if chunk:
                        obs_log.append(chunk)
                    return obsmoteur.ready(control) and 'state: "streaming"' in "".join(obs_log)
                halt = lambda process: obsmoteur.stop(process, control)
            else:
                encoder = subprocess.Popen(encoder_args(output, directory, mode, duration, prof, persist),
                                           stdout=log, stderr=subprocess.STDOUT)
                grab = lambda seconds: replay(ipc, seconds)
                is_ready = lambda: ipc.exists() and "update fps:" in progress.read()
                halt = stop_encoder
            started = time.time()
            warned = False
            paused_since = None
            lost = False
            image_checked = not persist
            with encoder:
                try:
                    while encoder.poll() is None:
                        if consume(directory / "stop"):
                            requested_stop = True
                            set_status(directory, "stopping")
                            break
                        if not ready and is_ready():
                            ready = True
                            set_status(directory, "buffer" if mode == "buffer" else "recording")
                            if persist:
                                fortnite.journal(f"IMAGE du jeu reçue par OBS ({time.time() - started:.1f} s "
                                                 "après le démarrage)")
                            if watcher:
                                watcher.start()
                            if persist:
                                read_bots(clips)
                        if persist and not ready and picker_cancelled():
                            # OBS never asks again by itself: leave, or the next game launch finds
                            # this dead buffer still running and shows no picker.
                            return time.time() - started
                        if persist and ready:
                            # Après le démarrage : le flux du jeu peut repasser en pause (fenêtre fermée,
                            # gamescope planté). OBS garde alors la dernière image : clips figés.
                            states = re.findall(r'state: "(\w+)"', progress.read())
                            if states and states[-1] == "paused" and paused_since is None:
                                paused_since = time.time()
                            elif states and states[-1] == "streaming":
                                paused_since = None
                                if lost:
                                    lost = False
                                    fortnite.journal("IMAGE du jeu revenue")
                            if paused_since and not lost and time.time() - paused_since > FLUX_PERDU:
                                lost = True
                                fortnite.journal("FLUX DU JEU PERDU (fenêtre fermée ou plantée) : "
                                                 "image figée jusqu'au redémarrage du tampon")
                        if persist and not ready and not warned and time.time() - started > SANS_IMAGE:
                            warned = True
                            fortnite.journal("CAPTURE SANS IMAGE : le portail attend le choix de la fenêtre")
                            notify("Clips Fortnite en pause : aucune image",
                                   "Choisis la fenêtre Fortnite dans « Partager l'écran » (onglet Fenêtre). "
                                   "Aucun clip n'est fait tant que l'image n'arrive pas.", urgent=True)
                        if mode == "buffer" and ready and consume(directory / "save"):
                            try:
                                raw = grab(duration)
                                if raw.parent != pending or not raw.is_file():
                                    raise RuntimeError("Le fichier du replay est introuvable.")
                                # Tampon lancé par Fortnite : F9 range dans ~/Vidéos/Fortnite/<jour>.
                                destination = (movies / "Fortnite" / datetime.date.today().isoformat()
                                               if persist else movies)
                                destination.mkdir(parents=True, exist_ok=True)
                                publish(raw, destination, mode, prof)
                            except (OSError, ValueError, RuntimeError) as error:
                                notify("Replay indisponible", str(error))
                        if ready and not clips.empty():
                            clip = clips.get()
                            try:
                                if clip.get("fin"):
                                    resume_partie(partie)
                                    read_bots(clips)
                                elif clip.get("bots"):
                                    sort_bots(movies, current, clip["bots"])
                                elif clip.get("placement"):
                                    match_placement(movies, clip, matches, written)
                                    read_bots(clips)
                                else:
                                    fortnite_clip(grab, pending, movies, duration, prof, clip, written,
                                                  partie, matches)
                                    current = None if clip["final"] else written[clip["id"]].name
                                    # Dernier filet : le premier clip de la session ne doit pas être noir.
                                    if not image_checked and clip["id"] in written:
                                        image_checked = True
                                        if is_black(written[clip["id"]]):
                                            fortnite.journal(f"CLIP NOIR {written[clip['id']].name} : "
                                                             "la capture ne reçoit pas l'image du jeu")
                                            notify("Clips Fortnite noirs",
                                                   "La capture ne voit pas le jeu. Arrête le tampon et "
                                                   "relance-le, puis choisis la fenêtre Fortnite.", urgent=True)
                            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
                                notify("Clip Fortnite indisponible", str(error))
                                fortnite.journal(f"ERREUR clip : {error!r}")
                        time.sleep(.15)
                finally:
                    if watcher:
                        watcher.stop.set()
                    halt(encoder)
                    resume_partie(partie)   # jeu fermé en pleine partie
                    if persist:
                        sort_bots(movies)
                if encoder.returncode not in (0, -signal.SIGINT) and not requested_stop:
                    text = log_path.read_text(errors="replace")
                    if not any(term in text.lower() for term in ("denied or cancelled", "cancelled by the user", "canceled by the user")):
                        notify("Capture vidéo", "Le moteur a arrêté la capture. Voir recorder.log.")
        if mode == "record" and output.is_file() and output.stat().st_size:
            publish(output, movies, mode, prof)
    finally:
        try:
            pending.rmdir()
        except OSError:
            pass


def main():
    if len(sys.argv) not in (4, 6):
        sys.exit("Usage : backend.py DOSSIER record|buffer|auto SECONDES [PRÉRÉGLAGE scale|crop]")
    directory = Path(sys.argv[1])
    mode, duration = sys.argv[2], int(sys.argv[3])
    preset, frame = sys.argv[4:6] if len(sys.argv) == 6 else ("1440-medium", "scale")
    if preset not in PRESETS or frame not in FRAMES:
        sys.exit("Préréglage de capture invalide.")
    if directory.parent != RUNTIME or not directory.name.startswith("capture-video-") or directory.is_symlink():
        sys.exit("Dossier de capture invalide.")
    persist = mode == "auto"
    if persist:
        # Démarré tout seul quand Fortnite tourne : un tampon normal, écran mémorisé.
        mode = "buffer"
        # Tampon intelligent : les clips sont coupés en direct, 5 min suffisent (demande de Saya, 2026-12-17).
        duration = fortnite.TAMPON
        AUTO_TOKEN.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    if mode not in {"record", "buffer"} or not 1 <= duration <= 21600:
        sys.exit("Paramètres de capture invalides.")
    try:
        with (RUNTIME / "capture-video-saya.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                notify("Capture vidéo", "Une capture est déjà en cours.")
                return
            for attempt in range(1, PICKER_TRIES + 1):
                cancelled = capture(directory, mode, duration, profile(preset, frame), persist)
                if cancelled is None:
                    break
                fortnite.journal(f"CHOIX DE FENÊTRE annulé après {cancelled:.1f} s (essai {attempt}/{PICKER_TRIES})")
                if cancelled > CANCEL_FAST or attempt == PICKER_TRIES:
                    notify("Clips Fortnite désactivés", "Choix de fenêtre annulé. Il sera redemandé au "
                           "prochain lancement de Fortnite.", urgent=True)
                    break
                time.sleep(2)
                if (directory / "stop").exists():
                    break
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        notify("Capture vidéo", str(error))
        raise
    finally:
        shutil.rmtree(directory)


if __name__ == "__main__":
    main()
