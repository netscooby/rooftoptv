"""Run the pinned CI browser suite list with caller-provided Node/Playwright."""
import json
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[2]


def main():
    config = json.loads((Path(__file__).with_name('browser-suites.json')).read_text())
    for name in config['suites']:
        path = ROOT/'tools/test'/name
        if path.parent != ROOT/'tools/test' or not path.is_file():
            raise ValueError('Invalid browser fixture name')
        subprocess.run(['node', str(path)], cwd=ROOT, env=os.environ, check=True, timeout=240)


if __name__ == '__main__':
    main()
