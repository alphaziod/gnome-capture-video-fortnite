"""Moteur OBS du tampon Fortnite : OBS tourne invisible (gamescope sans écran), sur la carte graphique.

- Configuration dédiée (~/.local/state/capture-video-saya/obs), séparée de l'OBS de l'utilisateur.
- Capture de la fenêtre du jeu par le portail ; le choix est mémorisé par OBS (RestoreToken).
- Réduction à la taille du profil en direct par OBS (lanczos, carte graphique), encodage AV1 matériel :
  un clip n'est qu'une découpe du fichier sauvé, jamais converti.
- Pilotage sans réseau par obs-pilote.py (fichiers dans le dossier runtime du tampon).
"""

import configparser
import json
import os
import signal
import subprocess
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CONFIG = Path.home() / ".local/state/capture-video-saya/obs"
OBS_DIR = CONFIG / "obs-studio"
NAME = "Capture video Fortnite"
SCENE = "Scène"
GAME = "Jeu"


def _token():
    """Choix de fenêtre mémorisé par OBS à la dernière fermeture."""
    path = OBS_DIR / "basic/scenes" / f"{NAME}.json"
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return ""
    for source in data.get("sources", []):
        if source.get("name") == GAME:
            return source.get("settings", {}).get("RestoreToken", "")
    return ""


def _ini(path, sections):
    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str
    for section, values in sections.items():
        parser[section] = {key: str(value) for key, value in values.items()}
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w") as handle:
        parser.write(handle, space_around_delimiters=False)


def write_config(pending, duration, prof):
    """(Ré)écrit la configuration OBS ; garde le choix de fenêtre déjà fait."""
    token = _token()
    width, height = prof["output"]
    for name in ("global.ini", "user.ini"):
        _ini(OBS_DIR / name, {
            "General": {"FirstRun": "true", "LastVersion": "553648131", "EnableAutoUpdates": "false"},
            "BasicWindow": {"SysTrayEnabled": "false", "WarnBeforeStoppingRecord": "false",
                            "WarnBeforeStoppingStream": "false", "ShowTransitions": "false"},
            "Basic": {"Profile": NAME, "ProfileDir": NAME, "SceneCollection": NAME,
                      "SceneCollectionFile": NAME},
        })
    profile = OBS_DIR / "basic/profiles" / NAME
    _ini(profile / "basic.ini", {
        "General": {"Name": NAME},
        "Output": {"Mode": "Advanced", "FilenameFormatting": "%CCYY-%MM-%DD %hh-%mm-%ss",
                   "DelayEnable": "false", "Reconnect": "false"},
        "AdvOut": {"RecType": "Standard", "RecFilePath": str(pending), "RecFormat2": "mkv",
                   "RecEncoder": "av1_ffmpeg_vaapi_tex", "RecTracks": "3",
                   "RecRB": "true", "RecRBTime": str(duration), "RecRBSize": "16384",
                   "RecRBPrefix": "Replay", "Track1Name": "Son système", "Track2Name": "Micro"},
        "Video": {"BaseCX": width, "BaseCY": height, "OutputCX": width, "OutputCY": height,
                  "FPSType": "0", "FPSCommon": "60", "ScaleType": "lanczos", "ColorFormat": "NV12",
                  "ColorSpace": "709", "ColorRange": "Partial"},
        "Audio": {"SampleRate": "48000", "ChannelSetup": "Stereo"},
    })
    (profile / "recordEncoder.json").write_text(json.dumps({
        "rate_control": "CBR", "bitrate": prof["bitrate"], "keyint_sec": 1,
        "vaapi_device": "/dev/dri/renderD128",
    }))
    game_uuid, scene_uuid = str(uuid.uuid4()), str(uuid.uuid4())
    collection = {
        "name": NAME,
        "current_scene": SCENE, "current_program_scene": SCENE,
        "scene_order": [{"name": SCENE}],
        "DesktopAudioDevice1": {"id": "pulse_output_capture", "versioned_id": "pulse_output_capture",
                                "name": "Son système", "uuid": str(uuid.uuid4()),
                                "settings": {"device_id": "default"}, "mixers": 1, "volume": 1.0},
        "AuxAudioDevice1": {"id": "pulse_input_capture", "versioned_id": "pulse_input_capture",
                            "name": "Micro", "uuid": str(uuid.uuid4()),
                            "settings": {"device_id": "default"}, "mixers": 2, "volume": 1.0},
        "sources": [
            {"id": "pipewire-window-capture-source", "versioned_id": "pipewire-window-capture-source",
             "name": GAME, "uuid": game_uuid, "enabled": True, "mixers": 0,
             "settings": {"RestoreToken": token, "ShowCursor": False}},
            {"id": "scene", "versioned_id": "scene", "name": SCENE, "uuid": scene_uuid, "enabled": True,
             "mixers": 0, "settings": {"id_counter": 1, "custom_size": False, "items": [{
                 "name": GAME, "source_uuid": game_uuid, "visible": True, "locked": True, "id": 1,
                 "rot": 0.0, "pos": {"x": 0.0, "y": 0.0}, "scale": {"x": 1.0, "y": 1.0}, "align": 5,
                 # OBS_BOUNDS_SCALE_INNER follows PipeWire resizes without restarting the buffer.
                 "bounds_type": 2, "bounds_align": 0, "bounds": {"x": width, "y": height},
                 "crop_left": 0, "crop_top": 0, "crop_right": 0, "crop_bottom": 0,
                 "scale_filter": "lanczos", "blend_method": "default", "blend_type": "normal"}]}},
        ],
        "transitions": [], "current_transition": "Fade", "transition_duration": 300,
        "modules": {"scripts-tool": [{"path": str(ROOT / "obs-pilote.py"), "settings": {}}]},
    }
    scenes = OBS_DIR / "basic/scenes"
    scenes.mkdir(parents=True, exist_ok=True)
    (scenes / f"{NAME}.json").write_text(json.dumps(collection, ensure_ascii=False, indent=1))


def start(directory, pending, duration, prof, log):
    """Lance OBS invisible ; renvoie le processus (gamescope sans écran qui porte OBS)."""
    write_config(pending, duration, prof)
    for name in ("ready", "saved", "save", "quit"):
        (directory / name).unlink(missing_ok=True)
    env = dict(os.environ, XDG_CONFIG_HOME=str(CONFIG), CAPTURE_VIDEO_CONTROLE=str(directory))
    return subprocess.Popen(
        ["/usr/bin/gamescope", "--backend", "headless", "-w", "320", "-h", "180", "--",
         "/usr/bin/obs", "--multi", "--disable-shutdown-check", "--disable-updater",
         "--profile", NAME, "--collection", NAME, "--startreplaybuffer"],
        env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)


def ready(directory):
    return (directory / "ready").exists()


def save(directory, timeout=30):
    """Sauve tout le tampon ; renvoie le chemin du fichier écrit par OBS."""
    saved = directory / "saved"
    saved.unlink(missing_ok=True)
    (directory / "save").write_text("1")
    limit = time.time() + timeout
    while time.time() < limit:
        if saved.exists():
            text = saved.read_text().strip()
            saved.unlink(missing_ok=True)
            if not text:
                raise RuntimeError("OBS n'a pas de tampon actif.")
            path = Path(text)
            # OBS rend la main quand le fichier est fermé ; on attend juste qu'il soit stable.
            size = -1
            while path.is_file() and path.stat().st_size != size and time.time() < limit:
                size = path.stat().st_size
                time.sleep(0.1)
            return path
        time.sleep(0.05)
    raise RuntimeError("OBS n'a pas sauvé le tampon à temps.")


def stop(process, directory):
    """Keep the private X server alive while OBS shuts down its hotkey thread."""
    if process.poll() is not None:
        return
    try:
        (directory / "quit").touch()
        process.wait(timeout=10)
        return
    except (OSError, subprocess.TimeoutExpired):
        if process.poll() is not None:
            return
    try:
        process.terminate()
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait()
