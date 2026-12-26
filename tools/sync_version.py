"""Check or synchronize release labels from Android's versionName authority.

API protocol versions and persisted schema versions are independent contracts.
"""
import argparse
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]


def labels(root=ROOT):
    gradle = (root/'android/app/build.gradle.kts').read_text(encoding='utf-8')
    version = re.search(r'versionName = "([^"]+)"', gradle)[1]
    code = int(re.search(r'versionCode = (\d+)', gradle)[1])
    return version, code


def synchronize(root=ROOT, write=False):
    version, code = labels(root)
    changes = []
    patterns = {
        'server/server.py': [(r'(PRODUCT_VERSION = ")[^"]+("\s)', r'\g<1>'+version+r'\2')],
        'web/index.html': [(r"(const CLIENT_VERSION = ')[^']+(';)", r'\g<1>'+version+r'\2')],
        'web/config.html': [(r'rooftoptv-source-[A-Za-z0-9_.-]+\.tar\.gz', 'rooftoptv-source-'+version+'.tar.gz')],
        'NOTICE': [(r'rooftoptv-source-[A-Za-z0-9_.-]+\.tar\.gz', 'rooftoptv-source-'+version+'.tar.gz')],
    }
    for name, rules in patterns.items():
        path = root/name
        before = path.read_text(encoding='utf-8')
        after = before
        for pattern, replacement in rules:
            after, count = re.subn(pattern, replacement, after)
            if not count:
                raise ValueError('Missing release label in '+name)
        if before != after:
            changes.append(name)
            if write:
                path.write_text(after, encoding='utf-8')
    return changes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--write', action='store_true', help='update generated labels after changing versionName')
    parser.add_argument('--check', action='store_true', help='fail if generated labels are out of date (default)')
    args = parser.parse_args()
    changes = synchronize(write=args.write)
    if changes and not args.write:
        parser.exit(1, 'Release labels differ: '+', '.join(changes)+'\nRun python tools/sync_version.py --write.\n')
    print('Release labels match Android versionName; API/schema versions remain independent.')


if __name__ == '__main__':
    main()
