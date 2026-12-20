import os
from pathlib import Path
import runpy
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1] / "capture-video@saya"
sys.path.insert(0, str(ROOT))
import obsmoteur


class StopTest(unittest.TestCase):
    def test_obs_exits_first(self):
        process = Mock()
        process.poll.return_value = None
        obs = Mock()
        obs.obs_frontend_replay_buffer_active.side_effect = [True, True, False]
        with tempfile.TemporaryDirectory() as tmp, patch.dict(sys.modules, obspython=obs), \
                patch.dict(os.environ, CAPTURE_VIDEO_CONTROLE=tmp), patch("os.kill") as send:
            tick = runpy.run_path(str(ROOT / "obs-pilote.py"))["_tick"]

            def wait(timeout):
                self.assertTrue((Path(tmp) / "quit").exists())
                tick()
                tick()
                obs.obs_frontend_replay_buffer_stop.assert_called_once()
                send.assert_not_called()
                tick()
                obs.remove_current_callback.assert_called_once()
                send.assert_called_once_with(os.getpid(), signal.SIGTERM)

            process.wait.side_effect = wait
            obsmoteur.stop(process, Path(tmp))
            process.wait.assert_called_once_with(timeout=10)
            process.terminate.assert_not_called()

    def test_unresponsive_obs(self):
        process = Mock()
        process.poll.return_value = None
        process.wait.side_effect = [subprocess.TimeoutExpired("gamescope", 10), 0]
        with tempfile.TemporaryDirectory() as tmp:
            obsmoteur.stop(process, Path(tmp))
        process.terminate.assert_called_once()
        self.assertEqual(process.wait.call_count, 2)
