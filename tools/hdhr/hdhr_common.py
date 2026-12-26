"""Shared standard-library HTTP and parsing support for RooftopTV HDHomeRun tools."""

import argparse
import html
import http.client
import ipaddress
import json
import math
import re
import socket
import ssl
import urllib.parse

ROW_RE = re.compile(r'<tr\b[^>]*>\s*<td\b[^>]*>(.*?)</td>\s*<td\b[^>]*>(.*?)</td>\s*</tr>', re.S | re.I)


def text(value):
    return ''.join(c for c in str(value) if c.isprintable())[:512]


def parse_rows(page):
    def clean(value):
        return text(' '.join(html.unescape(re.sub('<[^>]+>', '', value)).split()))
    return {clean(k): clean(v) for k, v in ROW_RE.findall(page)}


def seconds(value):
    result = float(value)
    if not math.isfinite(result) or not 0 < result <= 86400:
        raise argparse.ArgumentTypeError('must be finite, greater than zero and at most 86400 seconds')
    return result


def integer(value):
    result = int(value)
    if result < 1:
        raise argparse.ArgumentTypeError('must be a positive integer')
    return result


def indexes(value):
    if value.lower() == 'none':
        return set()
    try:
        result = {int(part) for part in value.split(',')}
    except ValueError:
        raise argparse.ArgumentTypeError('use comma-separated tuner indexes, or none') from None
    if not result or min(result) < 0 or max(result) > 63:
        raise argparse.ArgumentTypeError('tuner indexes must be between 0 and 63')
    return result


def parsed_url(value):
    if any(ord(c) <= 32 or ord(c) == 127 for c in value):
        raise ValueError('URL contains control characters or whitespace')
    parsed = urllib.parse.urlsplit(value)
    if (parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username is not None
            or parsed.password is not None or parsed.query or parsed.fragment):
        raise ValueError('use HTTP(S) without URL credentials, query or fragment')
    parsed.port
    return parsed


def addresses(hostname):
    return sorted({str(ipaddress.ip_address(info[4][0]))
                   for info in socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)})


class DeviceError(OSError):
    def __init__(self, message, code=''):
        super().__init__(text(message))
        self.code = code


class Response:
    def __init__(self, connection, response, sock):
        self.connection, self.response, self.sock = connection, response, sock

    def close(self):
        self.response.close()
        self.connection.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def read(self, size):
        return self.response.read(size)

    def read1(self, size):
        return self.response.read1(size)


class Device:
    def __init__(self, host, timeout=5):
        self.url = parsed_url(host if '://' in host else 'http://' + host)
        if self.url.path not in ('', '/'):
            raise ValueError('device address must not contain a path')
        self.hostname = self.url.hostname
        self.pins = addresses(self.hostname)
        if not self.pins:
            raise ValueError('device address did not resolve')
        self.timeout = timeout
        self.info = {}

    def open(self, scheme, port, path, timeout=None, on_socket=None):
        """Connect directly to a chosen-device address; no proxies or redirects.

        The original selected hostname remains the HTTP Host and TLS identity.
        Every connection uses the pinned address set, without a second DNS lookup.
        """
        timeout = self.timeout if timeout is None else timeout
        cls = http.client.HTTPSConnection if scheme == 'https' else http.client.HTTPConnection
        connection = cls(self.hostname, port, timeout=timeout)
        sock = None
        try:
            # A single resolved destination per request keeps connection time bounded.
            sock = socket.create_connection((self.pins[0], port), timeout=timeout)
            if scheme == 'https':
                sock = ssl.create_default_context().wrap_socket(sock, server_hostname=self.hostname)
            connection.sock = sock
            if on_socket:
                on_socket(sock)
            connection.request('GET', path, headers={'Connection': 'close', 'User-Agent': 'RooftopTV-HDHomeRun-tools'})
            response = connection.getresponse()
            if response.status != 200:
                detail = text(response.getheader('X-HDHomeRun-Error') or f'HTTP {response.status}')
                code = detail[:3] if re.match(r'^\d{3}(?:\s|$)', detail) else str(response.status)
                response.close()
                raise DeviceError(detail, code)
            return Response(connection, response, sock)
        except BaseException:
            connection.close()
            if sock is not None:
                sock.close()
            raise

    def get(self, path, timeout=None):
        port = self.url.port or (443 if self.url.scheme == 'https' else 80)
        with self.open(self.url.scheme, port, path, timeout) as response:
            body = response.read(2 * 1024 * 1024 + 1)
        if len(body) > 2 * 1024 * 1024:
            raise ValueError('device metadata exceeds 2 MiB')
        return body.decode('utf-8', 'replace')

    def discover(self):
        data = json.loads(self.get('/discover.json'))
        if not isinstance(data, dict):
            raise ValueError('invalid discovery response')
        # Never retain DeviceAuth in diagnostic state/output.
        self.info = {key: data.get(key) for key in ('FriendlyName', 'ModelNumber', 'DeviceID', 'TunerCount')}
        return self.info

    def lineup(self):
        data = json.loads(self.get('/lineup.json'))
        if not isinstance(data, list) or any(not isinstance(row, dict) for row in data):
            raise ValueError('invalid lineup response')
        rows = [row for row in data if row.get('GuideNumber')]
        if any(not re.fullmatch(r'\d+(?:\.\d+)?', str(row['GuideNumber'])) for row in rows):
            raise ValueError('invalid channel number in lineup')
        return rows

    def summary(self):
        rows = parse_rows(self.get('/tuners.html'))
        result = {int(m.group(1)): value for key, value in rows.items()
                  if (m := re.fullmatch(r'Tuner (\d+) Channel', key))}
        if not result:
            raise ValueError('no tuners listed by device')
        if len(result) > 64 or max(result) > 63:
            raise ValueError('unsupported tuner index/count in summary')
        return result

    def status(self, index, timeout=None):
        rows = parse_rows(self.get(f'/tuners.html?page=tuner{index}', timeout))
        if 'Virtual Channel' not in rows:
            raise ValueError('invalid tuner status response')
        return rows

    def stream_target(self, channel, index):
        advertised = channel.get('URL')
        parsed = parsed_url(advertised) if advertised else None
        if parsed:
            alias = re.fullmatch(r'hdhr-([0-9a-f]{8})\.local', parsed.hostname, re.I)
            known_alias = alias and alias.group(1).lower() == str(self.info.get('DeviceID', '')).lower()
            if parsed.hostname.lower() != self.hostname.lower() and not known_alias:
                try:
                    same_address = str(ipaddress.ip_address(parsed.hostname)) in self.pins
                except ValueError:
                    same_address = False
                if not same_address:
                    raise ValueError('lineup URL points away from the selected device')
            if not re.fullmatch(r'/(?:auto|tuner\d+)/v' + re.escape(str(channel['GuideNumber'])), parsed.path):
                raise ValueError('unexpected lineup stream path')
        return (parsed.scheme if parsed else 'http',
                (parsed.port or (443 if parsed.scheme == 'https' else 80)) if parsed else 5004,
                f'/tuner{index}/v{channel["GuideNumber"]}')
