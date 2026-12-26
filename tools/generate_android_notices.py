"""Generate distributable notices from Gradle's exact runtime inventory.

First run :app:writeRuntimeInventory. No workstation paths enter the asset.
"""
import io
from pathlib import Path
import re
import xml.etree.ElementTree as ET
import zipfile

ROOT = Path(__file__).resolve().parents[1]
NS = {'m': 'http://maven.apache.org/POM/4.0.0'}


def notices(data):
    found = []
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for name in sorted(archive.namelist()):
            if name == 'classes.jar':
                found.extend(notices(archive.read(name)))
            elif re.search(r'(?:^|/)(?:LICENSE[^/]*|NOTICE[^/]*|AL2\.0|LGPL2\.1)$', name, re.I):
                found.append((name, archive.read(name).decode('utf-8', 'replace').strip()))
    return found


def main():
    output = ['Rooftop TV — Android third-party notices',
              'Generated from the resolved runtime artifacts. Component versions and upstream license/notice texts follow.']
    texts = {}
    rows = (ROOT/'android/app/build/runtime-inventory.tsv').read_text().splitlines()
    inventory = []
    for row in rows:
        coordinate, artifact, pom = row.split('\t')
        metadata = ET.parse(pom).getroot()
        licenses = [(node.findtext('m:name', '', NS), node.findtext('m:url', '', NS))
                    for node in metadata.findall('m:licenses/m:license', NS)]
        bundled = notices(Path(artifact).read_bytes())
        if not licenses and coordinate.startswith('com.google.guava:'):
            # These artifacts inherit Apache-2.0 from their published guava-parent.
            licenses = [('Apache License 2.0 (guava-parent)', 'https://www.apache.org/licenses/LICENSE-2.0')]
        if not licenses:
            raise ValueError('Review missing license metadata: '+coordinate)
        entries = []
        for name, text in bundled:
            if text not in texts:
                texts[text] = len(texts)+1
            entries.append('Text %d (%s)' % (texts[text], name))
        output += ['', coordinate, *['%s — %s' % pair for pair in licenses], *entries]
        inventory.append({'coordinate': coordinate, 'licenses': licenses})
    for text, number in texts.items():
        output += ['', '='*50, 'Text %d' % number, text]
    # Most AndroidX AARs declare Apache-2.0 in their POM rather than shipping it.
    apache = next((text for text in texts if 'TERMS AND CONDITIONS FOR USE, REPRODUCTION, AND DISTRIBUTION' in text), None)
    if apache is None:
        raise ValueError('Full Apache-2.0 text missing from runtime artifacts')
    destination = ROOT/'android/app/src/main/assets/third-party-notices.txt'
    destination.parent.mkdir(parents=True, exist_ok=True)
    # APK assets must match the tagged bytes even on a Windows checkout.
    destination.write_bytes(('\n'.join(output)+'\n').encode('utf-8'))
    print('Generated notices for %d artifacts, %d distinct upstream texts' % (len(rows), len(texts)))


if __name__ == '__main__':
    main()
