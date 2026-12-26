"""Portable release names and the shared local source-offer contract."""
from pathlib import Path
import re


def version_from_tag(tag):
    if not re.fullmatch(r'v\d+\.\d+\.\d+(?:-[A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)*)?', tag):
        raise ValueError('expected a version tag with a leading v')
    return tag[1:]


def repository_url(value):
    value = value.removeprefix('https://github.com/').removesuffix('.git')
    if not re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?/[A-Za-z0-9_.-]+', value) or value.split('/')[-1] in ('.', '..'):
        raise ValueError('repository must be OWNER/REPOSITORY or its HTTPS GitHub URL')
    return 'https://github.com/' + value


def validate_source_offer(root, version):
    version_from_tag('v' + version)
    name = 'rooftoptv-source-' + version + '.tar.gz'
    config = (root/'web/config.html').read_text(encoding='utf-8')
    notice = (root/'NOTICE').read_text(encoding='utf-8')
    android = (root/'android/app/src/main/java/com/netscooby/rooftoptv/ThirdPartyNoticesView.kt').read_text(encoding='utf-8')
    if 'href="/' + name + '"' not in config or name not in notice:
        raise ValueError('Settings and NOTICE must identify the matching local source archive')
    dynamic_name = 'rooftoptv-source-${context.packageManager.getPackageInfo(context.packageName, 0).versionName}.tar.gz'
    if dynamic_name not in android:
        raise ValueError('Android notices must identify source by the installed version')
    return name
