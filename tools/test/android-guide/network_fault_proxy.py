"""Loopback-only fault proxy and endless synthetic rolling HLS for Android recovery analysis."""
import argparse
from collections import Counter, deque
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import socket
import threading
import time
from urllib.parse import parse_qs, urlsplit


class FaultProxy(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *_):
        pass

    def reply(self, status, body, content_type='application/json'):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        if isinstance(body, str):
            body = body.encode()
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Connection', 'keep-alive' if status == 200 else 'close')
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = status != 200

    def dispatch(self):
        url = urlsplit(self.path)
        if url.path == '/__fault':
            args = parse_qs(url.query)
            mode = args.get('mode', ['online'])[0]
            if mode not in ('online', 'disconnect', 'http503', 'hang', 'heartbeat', 'heartbeattimeout', 'drainresume', 'drainexpired'):
                return self.reply(400, {'error': 'bad fault mode'})
            with self.server.lock:
                self.server.mode = mode
                self.server.transitions.append({'at': round(time.monotonic() - self.server.started, 3), 'mode': mode})
            return self.reply(200, {'mode': mode})
        if url.path == '/__state':
            with self.server.lock:
                state = dict(mode=self.server.mode, active=self.server.active, peak=self.server.peak,
                             counters=dict(self.server.counters), transitions=list(self.server.transitions),
                             events=list(self.server.events))
            return self.reply(200, state)
        start = time.monotonic()
        op = url.path.split('/')[2] if url.path.startswith('/api/') else ('playlist' if url.path.endswith('.m3u8') else 'segment')
        with self.server.lock:
            mode = self.server.mode
            self.server.active += 1
            self.server.peak = max(self.server.peak, self.server.active)
            self.server.counters[f'{mode}:{op}'] += 1
        status = 0
        connection = None
        try:
            if mode == 'heartbeattimeout' and url.path.startswith('/api/ping/'):
                time.sleep(10)  # longer than the Android heartbeat read timeout
                status = 503
                return self.reply(503, {'error': 'Synthetic heartbeat timeout'})
            if mode in ('drainresume', 'drainexpired'):
                if op == 'watch':
                    with self.server.lock:
                        self.server.mode = 'online'
                    if mode == 'drainexpired':
                        time.sleep(45)  # expire the old point from the 60-second playlist
                elif op in ('playlist', 'segment'):
                    status = 503
                    return self.reply(503, {'error': 'Synthetic media-only outage'})
            if mode == 'disconnect':
                self.close_connection = True
                self.connection.shutdown(socket.SHUT_RDWR)
                return
            if mode == 'http503' or (mode == 'heartbeat' and url.path.startswith('/api/ping/')):
                status = 503
                return self.reply(503, {'error': 'Synthetic network outage'})
            if mode == 'hang':
                # A socket accepted before restoration can remain blackholed after the network returns.
                time.sleep(self.server.hang_seconds)
                status = 503
                return self.reply(503, {'error': 'Synthetic blackholed socket expired'})
            if url.path == '/phone-video.m3u8':
                latest = 28 + int((time.monotonic() - self.server.started) / 2)
                first = max(0, latest - 30)
                size = len(self.server.segments)
                lines = ['#EXTM3U', '#EXT-X-VERSION:3', '#EXT-X-TARGETDURATION:2',
                         f'#EXT-X-MEDIA-SEQUENCE:{first}', f'#EXT-X-DISCONTINUITY-SEQUENCE:{first // size}']
                for seq in range(first, latest):
                    if seq > first and seq % size == 0:
                        lines.append('#EXT-X-DISCONTINUITY')
                    duration, filename = self.server.segments[seq % size]
                    lines.extend([duration, f'{filename}?synthetic_sequence={seq}'])
                status = 200
                return self.reply(200, '\n'.join(lines) + '\n', 'application/vnd.apple.mpegurl')
            connection = HTTPConnection('127.0.0.1', self.server.upstream, timeout=90)
            length = int(self.headers.get('Content-Length', '0'))
            body = self.rfile.read(length) if length else None
            headers = {'Content-Type': self.headers.get('Content-Type', 'application/json')}
            connection.request(self.command, self.path, body=body, headers=headers)
            response = connection.getresponse()
            status = response.status
            content = response.read()
            if url.path == '/api/info' and status == 200:
                info = json.loads(content)
                info['back_buffer_s'] = self.server.back_buffer
                content = json.dumps(info).encode()
            self.reply(status, content, response.getheader('Content-Type', 'application/octet-stream'))
        except (ConnectionError, OSError):
            self.close_connection = True
        finally:
            if connection:
                connection.close()
            with self.server.lock:
                self.server.active -= 1
                self.server.events.append(dict(at=round(start - self.server.started, 3), op=op, mode=mode,
                                               duration=round(time.monotonic() - start, 3), status=status))

    do_GET = dispatch
    do_POST = dispatch


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('media_dir', type=Path)
    parser.add_argument('--port', type=int, default=18767)
    parser.add_argument('--upstream', type=int, default=18765)
    parser.add_argument('--back-buffer', type=int, default=60)
    parser.add_argument('--hang-seconds', type=int, default=85)
    args = parser.parse_args()
    lines = (args.media_dir / 'index.m3u8').read_text().splitlines()
    segments = [(line, lines[i + 1]) for i, line in enumerate(lines) if line.startswith('#EXTINF:')]
    assert len(segments) > 30 and all(not name.startswith(('http:', 'https:')) for _, name in segments)
    with ThreadingHTTPServer(('127.0.0.1', args.port), FaultProxy) as server:
        server.daemon_threads = True
        server.mode = 'online'
        server.started = time.monotonic()
        server.segments = segments
        server.upstream = args.upstream
        server.back_buffer = args.back_buffer
        server.hang_seconds = args.hang_seconds
        server.lock = threading.Lock()
        server.active = server.peak = 0
        server.counters = Counter()
        server.events = deque(maxlen=20000)
        server.transitions = []
        print(f'Loopback fault proxy listening on {args.port}', flush=True)
        server.serve_forever()


if __name__ == '__main__':
    main()
