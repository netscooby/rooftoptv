"""Small opt-in ADB acceptance helper; no fixture server or preference reset."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

sys.stdout.reconfigure(encoding='utf-8')
PACKAGE = 'com.netscooby.rooftoptv'


class TV:
    def __init__(self, adb, serial, output):
        self.base = [adb, '-s', serial]
        self.output = Path(output)
        self.output.mkdir(parents=True, exist_ok=True)

    def run(self, *args):
        return subprocess.check_output(self.base + list(args), text=True, encoding='utf-8', timeout=45).strip()

    def ui(self):
        for _ in range(5):
            try:
                result = self.run('shell', 'uiautomator', 'dump', '/sdcard/rooftoptv-acceptance.xml')
                if 'dumped to:' not in result:
                    time.sleep(1)
                    continue
                xml = self.run('exec-out', 'cat', '/sdcard/rooftoptv-acceptance.xml')
                tree = ET.fromstring(xml)
                (self.output / 'latest-ui.xml').write_text(xml, encoding='utf-8')
                return tree
            except (subprocess.CalledProcessError, ET.ParseError, subprocess.TimeoutExpired):
                time.sleep(1)
        raise AssertionError('TV UI did not become idle; stale hierarchy rejected')

    def tap(self, label):
        nodes = [n for n in self.ui().iter('node') if label in (n.get('text'), n.get('content-desc'))]
        for node in reversed(nodes):
            x1, y1, x2, y2 = map(int, re.findall(r'\d+', node.get('bounds')))
            if x2 > x1 and y2 > y1:
                self.run('shell', 'input', 'tap', str((x1+x2)//2), str((y1+y2)//2))
                time.sleep(0.7)  # Let Compose attach the next dialog before inspecting it.
                return
        raise AssertionError('No visible control: ' + label)

    def probe(self):
        return json.loads(self.run('shell', 'run-as', PACKAGE, 'cat', 'files/ui-acceptance.json'))

    def channel(self, guide):
        for _ in range(30):
            nodes = list(self.ui().iter('node'))
            labels = [n for n in nodes if re.match(r'^\d+\.\d+  ', n.get('text', ''))]
            match = next((n for n in labels if n.get('text').startswith(guide+'  ')), None)
            if match is not None:
                self.tap(match.get('text'))
                return
            assert labels, 'No channel labels'
            first = float(re.match(r'^[\d.]+', labels[0].get('text'))[0])
            start, end = (600, 950) if float(guide) < first else (950, 600)
            self.run('shell', 'input', 'swipe', '160', str(start), '160', str(end), '400')
        raise AssertionError('Channel not found: '+guide)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--adb', required=True); p.add_argument('--serial', required=True)
    p.add_argument('--output', required=True); p.add_argument('action', choices=['ui','probe','tap','key','channel','shot'])
    p.add_argument('value', nargs='?'); a=p.parse_args(); tv=TV(a.adb,a.serial,a.output)
    if a.action == 'ui': print(json.dumps([{'text':n.get('text'),'description':n.get('content-desc'),'bounds':n.get('bounds'),'focused':n.get('focused')} for n in tv.ui().iter('node') if n.get('text') or n.get('content-desc')],ensure_ascii=False))
    elif a.action == 'probe': print(json.dumps(tv.probe()))
    elif a.action == 'tap': tv.tap(a.value)
    elif a.action == 'key': tv.run('shell','input','keyevent',a.value)
    elif a.action == 'channel': tv.channel(a.value)
    elif a.action == 'shot':
        data=subprocess.check_output(tv.base+['exec-out','screencap','-p'],timeout=30)
        (tv.output/(a.value or 'screen.png')).write_bytes(data)
