"""Real password/settings browser flow against a disposable backend; no tuner."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
if __name__ == '__main__':
    output = ROOT / 'tools/test/.work/admin-auth'
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output) as temporary:
        root = Path(temporary)
        config = root / 'config.json'
        (root / 'recordings').mkdir()
        config.write_text(json.dumps({'state_file': str(root / 'dvr.json'),
            'recordings_dir': str(root / 'recordings'), 'use_vaapi': False}))
        spec = importlib.util.spec_from_file_location('admin_browser_server', ROOT / 'server/server.py')
        server = importlib.util.module_from_spec(spec)
        with patch.dict(os.environ, ROOFTOPTV_CONFIG=str(config)):
            spec.loader.exec_module(server)
        server.shown_lineup = lambda **kwargs: []  # Metadata only; never contact a tuner.
        listener = server.BoundedHTTPServer(('127.0.0.1', 0), server.Handler)
        thread = threading.Thread(target=listener.serve_forever, daemon=True)
        thread.start()
        try:
            result = subprocess.run(['node', str(ROOT / 'tools/test/admin_auth_web_test.js'),
                'http://127.0.0.1:' + str(listener.server_port)], cwd=ROOT)
            if result.returncode:
                raise SystemExit(result.returncode)
        finally:
            listener.shutdown(); listener.server_close(); thread.join(5)
