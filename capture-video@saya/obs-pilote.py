"""Script interne d'OBS (chargé par OBS, pas par Python seul) : pilote le tampon par fichiers.

Dossier de contrôle = variable CAPTURE_VIDEO_CONTROLE (dossier runtime du tampon) :
  save        → sauvegarde du tampon ; à la fin, « saved » contient le chemin du fichier écrit
  ready       ← écrit quand le tampon tourne
"""

import os

import obspython as obs

CONTROLE = os.environ.get("CAPTURE_VIDEO_CONTROLE", "")


def _write(name, text):
    if not CONTROLE:
        return
    path = os.path.join(CONTROLE, name)
    with open(path + ".tmp", "w") as handle:
        handle.write(text)
    os.replace(path + ".tmp", path)


def _tick():
    if not CONTROLE:
        return
    path = os.path.join(CONTROLE, "save")
    try:
        os.unlink(path)
    except FileNotFoundError:
        return
    if obs.obs_frontend_replay_buffer_active():
        obs.obs_frontend_replay_buffer_save()
    else:
        _write("saved", "")


def _event(event):
    if event == obs.OBS_FRONTEND_EVENT_REPLAY_BUFFER_STARTED:
        _write("ready", "1")
    elif event == obs.OBS_FRONTEND_EVENT_REPLAY_BUFFER_SAVED:
        _write("saved", obs.obs_frontend_get_last_replay() or "")
    elif event == obs.OBS_FRONTEND_EVENT_FINISHED_LOADING:
        if not obs.obs_frontend_replay_buffer_active():
            obs.obs_frontend_replay_buffer_start()


def script_description():
    return "Capture vidéo (Saya) : pilote du tampon"


def script_load(settings):
    obs.obs_frontend_add_event_callback(_event)
    obs.timer_add(_tick, 100)


def script_unload():
    obs.timer_remove(_tick)
