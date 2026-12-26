"""Network-only tuner input and administrator-installed executable trust checks."""
import http.client
import ipaddress
import os
import json
import re
from pathlib import Path
import socket
import stat
import urllib.parse
import urllib.request
import urllib.error
TRUSTED_TOOL_ROOTS = (Path('/opt/rooftoptv-nextgen'), Path('/usr/lib/jellyfin-ffmpeg'))


def source_url(value):
    if not isinstance(value, str) or any(ord(c) < 33 or ord(c) == 127 for c in value):
        raise ValueError('invalid tuner stream URL')
    u = urllib.parse.urlsplit(value)
    if (u.scheme not in ('http', 'https') or not u.hostname or u.username is not None
            or u.password is not None or u.fragment or not 0 < (u.port or 80) < 65536):
        raise ValueError('tuner streams must use HTTP or HTTPS without credentials or fragments')
    return u


def addresses(host):
    return {ipaddress.ip_address(row[4][0].split('%')[0])
            for row in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)}


def tuner_address(tuner):
    u = source_url('http://' + tuner)
    if u.path or u.query:
        raise ValueError('configured tuner must be a hostname or IP, optionally with a port')
    return u


def device_stream_alias(host, device_id):
    return (bool(re.fullmatch(r'[0-9a-fA-F]{8}', str(device_id or ''))) and
            host.lower().rstrip('.') == 'hdhr-' + str(device_id).lower() + '.local')


def rewrite_tuner_source(url, tuner, device_id=None):
    """Single-device authority replacement; never borrow the metadata port.

    Only the configured name, its verified DeviceID alias, or an alias resolving
    exclusively to its addresses is accepted. Preserve the stream URL remainder.
    """
    u, configured = source_url(url), tuner_address(tuner)
    host = u.hostname.lower().rstrip('.')
    if host != configured.hostname.lower().rstrip('.'):
        if re.fullmatch(r'hdhr-[0-9a-f]{8}\.local', host):
            if not device_stream_alias(host, device_id):
                raise ValueError('stream device identity does not match the configured tuner')
        else:
            ips = addresses(u.hostname)
            if not ips or not ips.issubset(addresses(configured.hostname)):
                raise ValueError('stream destination does not belong to the configured tuner')
    authority = configured.hostname
    if ':' in authority:
        authority = '[' + authority + ']'
    if u.port is not None:
        authority += ':' + str(u.port)
    return u._replace(netloc=authority).geturl()


def open_source(url, tuner, timeout=15):
    """Pin each connection to a tuner address; recheck every redirect before opening.

    Ignore ambient HTTP proxies. Normalize verified single-device aliases to the
    configured host, preserving the stream port/path/query. No file/FTP/data handler.
    """
    configured = tuner_address(tuner)
    approved = addresses(configured.hostname)
    if not approved:
        raise ValueError('configured tuner has no usable addresses')
    identity = []

    def normalize(value):
        u = source_url(value)
        host = u.hostname.lower().rstrip('.')
        if (host != configured.hostname.lower().rstrip('.') and
                re.fullmatch(r'hdhr-[0-9a-f]{8}\.local', host) and not identity):
            # Fetch identity only from the pinned configured device. No proxies,
            # redirects or advertised host lookup; never expose DeviceAuth.
            connection = http.client.HTTPConnection(configured.hostname, configured.port or 80, timeout=timeout)
            try:
                connection.sock = socket.create_connection((str(sorted(approved, key=str)[0]), configured.port or 80), timeout)
                connection.request('GET', '/discover.json')
                response = connection.getresponse()
                if response.status != 200:
                    raise ValueError('configured tuner identity lookup failed')
                data = response.read(65537)
                if len(data) > 65536:
                    raise ValueError('configured tuner identity response too large')
                metadata = json.loads(data)
                identity.append(metadata.get('DeviceID') if isinstance(metadata, dict) else None)
            finally:
                connection.close()
        return rewrite_tuner_source(value, tuner, identity[0] if identity else None)

    url = normalize(url)

    def destination(value):
        u = source_url(value)
        ips = addresses(u.hostname)
        if not ips or not ips.issubset(approved):
            raise ValueError('stream destination does not belong to the configured tuner')
        return str(sorted(ips, key=str)[0])

    class HTTP(http.client.HTTPConnection):
        def connect(self):
            host = '['+self.host+']' if ':' in self.host else self.host
            self.sock = socket.create_connection((destination('http://'+host+':'+str(self.port)), self.port), self.timeout)

    class HTTPS(http.client.HTTPSConnection):
        def connect(self):
            # Validate TLS using the advertised hostname, connect to the pinned IP.
            ip = destination('https://'+ ('['+self.host+']' if ':' in self.host else self.host)+':'+str(self.port))
            raw = socket.create_connection((ip, self.port), self.timeout)
            try:
                self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
            except BaseException:
                raw.close()
                raise

    class HTTPHandler(urllib.request.HTTPHandler):
        def http_open(self, req):
            destination(req.full_url)
            return self.do_open(HTTP, req)

    class HTTPSHandler(urllib.request.HTTPSHandler):
        def https_open(self, req):
            destination(req.full_url)
            return self.do_open(HTTPS, req)

    class Redirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            try:
                newurl = normalize(newurl)
                destination(newurl)
            except Exception:
                fp.close()
                raise
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    destination(url)
    try:
        return urllib.request.build_opener(urllib.request.ProxyHandler({}), HTTPHandler(), HTTPSHandler(), Redirect()).open(url, timeout=timeout)
    except urllib.error.HTTPError as error:
        error.close()
        raise


def trusted_tools(directory):
    if any(c in str(directory) for c in (':', '$')) or any(ord(c) < 32 for c in str(directory)):
        raise ValueError('NextGen tools path must not contain loader separators, expansions or control characters')
    base = Path(directory)
    roots = TRUSTED_TOOL_ROOTS
    if os.name != 'posix' or not base.is_absolute() or not any(base == r or r in base.parents for r in roots):
        raise ValueError('NextGen tools must be installed by root under /opt/rooftoptv-nextgen or /usr/lib/jellyfin-ffmpeg')
    resolved_base = base.resolve(strict=True)
    if not any(resolved_base == r or r in resolved_base.parents for r in roots):
        raise ValueError('NextGen tools must resolve inside an approved installation directory')

    def protected(path):
        resolved = path.resolve(strict=True)
        for part in (resolved, *resolved.parents, path, *path.parents):
            info = part.stat()
            if info.st_uid != 0 or info.st_mode & 0o022:
                raise ValueError('NextGen tools, libraries and parent directories must be root-owned and not group/world writable')
        return resolved

    protected(base)
    # Include all private libraries/drivers and resolved symlink targets, not just
    # the two binaries. Do not follow directory symlinks recursively.
    count = 0
    for parent, dirs, files in os.walk(base):
        for name in dirs + files:
            count += 1
            if count > 10000:
                raise ValueError('NextGen tools tree is too large to verify')
            item = Path(parent)/name
            resolved = protected(item)
            if item.is_symlink() and resolved.is_dir():
                raise ValueError('NextGen private library directories must not be symlinks')
            if not (resolved.is_dir() or resolved.is_file()):
                raise ValueError('NextGen tools must contain only regular files and directories')
    for name in ('ffmpeg', 'ffprobe'):
        binary = protected(base/name)
        if not stat.S_ISREG(binary.stat().st_mode) or not os.access(binary, os.X_OK):
            raise ValueError('NextGen tools require executable ffmpeg and ffprobe')
    return base
