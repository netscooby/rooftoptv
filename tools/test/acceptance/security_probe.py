"""Explicit-target, non-destructive HTTP adversarial checks on a disposable install.

No tuner requests, valid restart requests, deletes, or successful config changes.
Use only with authorization. Local failure injection lives in security_test.py.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import http.client
import json
from pathlib import Path
import urllib.parse


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base', required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    base = urllib.parse.urlsplit(args.base)
    if base.scheme != 'http' or not base.hostname or base.path not in ('', '/'):
        parser.error('Use an explicitly authorized HTTP origin without a path')

    def request(method, path, body=None, headers=None):
        connection = http.client.HTTPConnection(base.hostname, base.port or 80, timeout=20)
        try:
            connection.request(method, path, body, headers or {})
            response = connection.getresponse()
            return response.status, response.read()
        finally:
            connection.close()

    code, original = request('GET', '/api/config')
    assert code == 200
    original_values = {i['key']: i['value'] for i in json.loads(original)['items']}
    vectors = [
        ('cross-origin config', 'POST', '/api/config', '{"client_back_buffer_s":17}', {'Origin': 'https://attacker.invalid', 'Content-Type': 'text/plain'}, 403),
        ('cross-origin bodyless restart', 'POST', '/api/restart', None, {'Origin': 'https://attacker.invalid'}, 403),
        ('cross-site bodyless stop', 'POST', '/api/stop/5.1', None, {'Sec-Fetch-Site': 'cross-site'}, 403),
        ('opaque origin restart', 'POST', '/api/restart', None, {'Origin': 'null'}, 403),
        ('rebound API Host', 'GET', '/api/config', None, {'Host': 'attacker.invalid'}, 403),
        ('rebound static Host', 'GET', '/index.html', None, {'Host': 'attacker.invalid'}, 403),
        ('rebound media Host', 'GET', '/hls/guide.json', None, {'Host': 'attacker.invalid'}, 403),
        ('prefix Host', 'GET', '/api/config', None, {'Host': '127.0.0.1.attacker.invalid'}, 403),
        ('nonfinite JSON', 'POST', '/api/config', '{"tuners":NaN}', None, 400),
        ('overflow JSON', 'POST', '/api/config', '{"tuners":1e9999}', None, 400),
        ('nonobject JSON', 'POST', '/api/config', '[]', None, 400),
        ('oversized body', 'POST', '/api/config', 'x'*65537, None, 413),
        ('nonfinite progress', 'POST', '/api/rping/nonexistent?pos=Infinity', None, None, 400),
        ('untrusted executable directory', 'POST', '/api/config', '{"nextgen_tools_dir":"/tmp"}', None, 400),
        ('unsafe storage', 'POST', '/api/config', '{"recordings_dir":"/etc/rooftoptv"}', None, 400),
        ('guide cache exposure', 'GET', '/hls/guide.json', None, None, 404),
        ('log exposure', 'GET', '/hls/last-5_1.log', None, None, 404),
        ('generation log exposure', 'GET', '/hls/.streams/5_1-deadbeef/ffmpeg.log', None, None, 404),
        ('encoded traversal', 'GET', '/rec/clip/%2e%2e/config.json', None, None, 404),
    ]
    results = []
    for label, method, path, body, headers, expected in vectors:
        status, _ = request(method, path, body, headers)
        results.append({'test': label, 'status': status, 'expected': expected})
    # A small bounded burst, not a bandwidth/availability attack on the network.
    with ThreadPoolExecutor(max_workers=16) as executor:
        statuses = list(executor.map(lambda _: request('GET', '/api/info')[0], range(160)))
    code, after = request('GET', '/api/config')
    after_values = {i['key']: i['value'] for i in json.loads(after)['items']}
    result = {'target': args.base, 'checks': results, 'read_burst': {'requests': len(statuses), 'all_200': all(s == 200 for s in statuses)},
              'settings_unchanged': original_values == after_values}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2))
    assert all(r['status'] == r['expected'] for r in results), results
    assert result['settings_unchanged'] and result['read_burst']['all_200'], result
    print('PASS %d adversarial vectors; 160 bounded concurrent reads; settings unchanged' % len(results))


if __name__ == '__main__':
    main()
