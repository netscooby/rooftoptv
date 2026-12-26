"""Freeze matching tagged installer, signed Android APK and corresponding source.

Run after two clean signed builds and :app:writeRuntimeInventory. Credentials
stay outside this process and output. Existing frozen output is never replaced.
"""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import zipfile
import zlib
from release_metadata import repository_url, validate_source_offer, version_from_tag

ROOT = Path(__file__).resolve().parents[1]
CERTIFICATE = '26480d981bd2a4bfe2fbe42ac788d7875683ce99893ea8350cd893de8b19057b'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def git(*args):
    return subprocess.check_output(['git', *args], cwd=ROOT)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tag', required=True)
    parser.add_argument('--repository', required=True, help='OWNER/REPOSITORY for the destination release')
    parser.add_argument('--comparison-apk', type=Path, required=True,
                        help='APK saved from the first independent clean build of this tag')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    version = version_from_tag(args.tag)
    repository = repository_url(args.repository)
    if git('status', '--porcelain', '--untracked-files=normal').strip():
        raise ValueError('release requires a clean tagged checkout')
    commit = git('rev-parse', 'HEAD').decode().strip()
    if git('rev-parse', args.tag + '^{commit}').decode().strip() != commit:
        raise ValueError('tag does not identify HEAD')
    if git('cat-file', '-t', args.tag).strip() != b'tag':
        raise ValueError('an annotated release tag is required')
    subprocess.run([sys.executable, str(ROOT/'tools/privacy_check.py'), '--history'], cwd=ROOT, check=True)
    gradle = (ROOT/'android/app/build.gradle.kts').read_text()
    if re.search(r'versionName = "([^"]+)"', gradle)[1] != version:
        raise ValueError('Android version does not match tag')
    code = int(re.search(r'versionCode = (\d+)', gradle)[1])
    license_bytes = git('show', 'HEAD:LICENSE')
    if b'GNU AFFERO GENERAL PUBLIC LICENSE' not in license_bytes:
        raise ValueError('missing AGPLv3 project license')
    source_name = validate_source_offer(ROOT, version)
    source_url = f'{repository}/releases/download/{args.tag}/{source_name}'
    candidate = ROOT/'tools/test/.work/releases/rooftoptv-release.apk'
    apk_bytes = candidate.read_bytes()
    if digest(args.comparison_apk.read_bytes()) != digest(apk_bytes):
        raise ValueError('independent clean APK builds differ')
    sdk = Path(os.environ['ANDROID_HOME'])/'build-tools/34.0.0'
    signer = sdk/('apksigner.bat' if os.name == 'nt' else 'apksigner')
    verification = subprocess.check_output(
        [str(signer), 'verify', '--verbose', '--print-certs', str(candidate)], text=True)
    if re.findall(r'Signer #\d+ certificate SHA-256 digest: (\w+)', verification) != [CERTIFICATE]:
        raise ValueError('unexpected signing certificate')
    aapt = sdk/('aapt.exe' if os.name == 'nt' else 'aapt')
    badging = subprocess.check_output([str(aapt), 'dump', 'badging', str(candidate)], text=True)
    if (f"package: name='com.netscooby.rooftoptv' versionCode='{code}' versionName='{version}'" not in badging
            or 'application-debuggable' in badging):
        raise ValueError('unexpected APK identity/version or debug flag')
    with zipfile.ZipFile(io.BytesIO(apk_bytes)) as apk:
        if apk.read('assets/project-license.txt') != license_bytes:
            raise ValueError('APK project license differs from tagged source')
        if apk.read('assets/third-party-notices.txt') != git('show', 'HEAD:android/app/src/main/assets/third-party-notices.txt'):
            raise ValueError('APK third-party notices differ from tagged source')
        if not any(n.startswith('META-INF/LICENSE') for n in apk.namelist()):
            raise ValueError('upstream license resources missing from APK')
    inventory = []
    for row in (ROOT/'android/app/build/runtime-inventory.tsv').read_text().splitlines():
        coordinate, artifact, pom = row.split('\t')
        inventory.append(dict(coordinate=coordinate, artifact=Path(artifact).name,
                              artifact_sha256=digest(Path(artifact).read_bytes()),
                              pom_sha256=digest(Path(pom).read_bytes())))
    if not inventory:
        raise ValueError('empty runtime inventory')
    output = args.output or ROOT/'tools/test/.work/releases'/args.tag
    if output.exists():
        raise ValueError('frozen output already exists; choose a new empty directory')
    output.mkdir(parents=True)
    subprocess.run([sys.executable, str(ROOT/'tools/build_source_package.py'),
                    '--output', str(output/source_name)], cwd=ROOT, check=True)
    (output/'rooftoptv.apk').write_bytes(apk_bytes)
    installer = output/f'rooftoptv-install-{version}.tar.gz'
    build = [sys.executable, str(ROOT/'tools/build_install_package.py'), '--require-clean',
             '--apk', str(candidate), '--source', str(output/source_name), '--output']
    subprocess.run(build + [str(installer)], cwd=ROOT, check=True)
    # Rebuild to an ignored temporary location; do not replace the frozen copy.
    repeat = ROOT/'tools/test/.work'/f'installer-repeat-{args.tag}.tar.gz'
    subprocess.run(build + [str(repeat)], cwd=ROOT, check=True)
    if installer.read_bytes() != repeat.read_bytes():
        raise ValueError('installer builds differ')
    with tarfile.open(installer) as tar:
        embedded = tar.extractfile('rooftoptv-install/rooftoptv.apk').read()
        manifest = json.load(tar.extractfile('rooftoptv-install/MANIFEST.json'))
        if embedded != apk_bytes or manifest['base_commit'] != commit:
            raise ValueError('installer APK or commit differs')
        if tar.extractfile('rooftoptv-install/LICENSE').read() != license_bytes:
            raise ValueError('installer project license differs')
    for source_path, dest in [('LICENSE','LICENSE.txt'),('NOTICE','NOTICE.txt')]:
        (output/dest).write_bytes(git('show', 'HEAD:' + source_path))
    evidence = ROOT/'tools/test/.work/releases'
    shutil.copyfile(evidence/'rooftoptv-release.cer', output/'rooftoptv-release.cer')
    (output/'signature-verification.txt').write_bytes(verification.encode('utf-8'))
    (output/'package-version.txt').write_bytes((badging.splitlines()[0]+'\n').encode('utf-8'))
    (output/'runtime-dependencies.json').write_bytes((json.dumps(inventory, indent=2)+'\n').encode('utf-8'))
    artifacts = {p.name:dict(bytes=p.stat().st_size,sha256=digest(p.read_bytes())) for p in sorted(output.iterdir()) if p.is_file()}
    record = dict(release=args.tag, repository=repository,
                  prerelease='-' in version,
                  commit=commit, tree=git('rev-parse','HEAD^{tree}').decode().strip(),
                  annotated_tag_object=git('rev-parse',args.tag).decode().strip(),
                  project_license='AGPL-3.0-only', third_party_terms_preserved=True,
                  source_url=source_url,
                  android=dict(application_id='com.netscooby.rooftoptv',version_name=version,version_code=code,
                               certificate_sha256=CERTIFICATE,signature_verified=True,debuggable=False,
                               independent_clean_builds_identical=True),
                  installer=dict(clean_git_snapshot=True, repeated_builds_identical=True, embedded_apk_matches=True),
                  source=dict(complete_tagged_tree=True,includes_build_and_install_scripts=True),
                  toolchain=dict(os='Windows' if os.name=='nt' else sys.platform,
                                 java=subprocess.check_output(['java','-version'],stderr=subprocess.STDOUT,text=True).splitlines()[0],
                                 gradle='8.9',android_gradle_plugin='8.5.2',kotlin='1.9.24',android_sdk=34,
                                 build_tools='34.0.0',python=sys.version.split()[0],zlib=zlib.ZLIB_RUNTIME_VERSION,
                                 git=git('--version').decode().strip()), artifacts=artifacts)
    (output/'release-record.json').write_bytes((json.dumps(record,indent=2)+'\n').encode('utf-8'))
    privacy = [sys.executable, str(ROOT/'tools/privacy_check.py')]
    for artifact in sorted(output.iterdir()):
        if artifact.is_file():
            privacy += ['--archive', str(artifact)]
    subprocess.run(privacy, cwd=ROOT, check=True)
    # One complete checksum list; each primary download also gets a convenient sidecar.
    for name in ['rooftoptv.apk', installer.name, source_name]:
        (output/(name+'.sha256')).write_bytes((digest((output/name).read_bytes())+'  '+name+'\n').encode('ascii'))
    files = sorted(p for p in output.iterdir() if p.is_file())
    (output/'SHA256SUMS').write_bytes(''.join(digest(p.read_bytes())+'  '+p.name+'\n' for p in files).encode('ascii'))
    print('FROZEN', output)
    print(json.dumps(dict(commit=commit,artifacts=artifacts),indent=2))


if __name__ == '__main__':
    main()
