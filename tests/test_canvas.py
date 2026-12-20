import configparser
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'capture-video@saya'))
import obsmoteur


class CanvasTest(unittest.TestCase):
    def test_auto_capture(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(obsmoteur, 'OBS_DIR', Path(tmp)):
            basic = Path(tmp) / 'basic'
            scene = basic / 'scenes' / f'{obsmoteur.NAME}.json'
            for width, height in [(2560, 1440), (1920, 1080)]:
                obsmoteur.write_config(tmp, 300, {'output': (width, height), 'bitrate': 25000})
                ini = configparser.ConfigParser(interpolation=None)
                ini.read(basic / 'profiles' / obsmoteur.NAME / 'basic.ini')
                for key in ('Base', 'Output'):
                    self.assertEqual(ini.getint('Video', key + 'CX'), width)
                    self.assertEqual(ini.getint('Video', key + 'CY'), height)
                data = json.loads(scene.read_text())
                game, layout = data['sources']
                self.assertEqual(game['id'], 'pipewire-window-capture-source')
                item, = layout['settings']['items']
                self.assertEqual(item['bounds'], {'x': width, 'y': height})
                self.assertEqual(item['bounds_type'], 2)
                self.assertEqual(item['scale_filter'], 'lanczos')
                self.assertFalse(any(item['crop_' + edge] for edge in ('top', 'left', 'right', 'bottom')))
                if width == 2560:
                    game['settings']['RestoreToken'] = 'test'
                    scene.write_text(json.dumps(data))
                else:
                    self.assertEqual(game['settings']['RestoreToken'], 'test')
