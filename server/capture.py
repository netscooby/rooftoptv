"""Bounded HTTP tuner transport feeding only bytes to the ordinary encoder.

Runs in the broker-owned process group, so stop/restart owns the relay and FFmpeg.
"""
import json
import signal
import subprocess
import sys
from media_security import open_source


def run(settings):
    command = list(settings['command'])
    index = command.index('-i') + 1
    source = command[index]
    command[index] = 'pipe:0'
    command[index-1:index-1] = ['-protocol_whitelist', 'pipe', '-format_whitelist', 'mpegts']
    child = None
    response = None
    interrupted = False
    def stop(*_):
        nonlocal interrupted
        if interrupted:
            return
        interrupted = True
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        response = open_source(source, settings['tuner'])
        child = subprocess.Popen(command, stdin=subprocess.PIPE, bufsize=0)
        while child.poll() is None:
            chunk = response.read1(64*1024)
            if not chunk:
                break
            pending = memoryview(chunk)
            while pending:
                n = child.stdin.write(pending)
                if not n:
                    raise BrokenPipeError('encoder closed input')
                pending = pending[n:]
        child.stdin.close()
        return child.wait(timeout=30)
    except KeyboardInterrupt:
        return 0
    finally:
        if response:
            response.close()
        if child:
            if not child.stdin.closed:
                child.stdin.close()
            if child.poll() is None:
                # The broker signals this whole process group. Sending a second
                # SIGINT here can abort FFmpeg while publishing its final HLS
                # playlist. EOF lets it finish; escalate only after the deadline.
                if not interrupted:
                    child.send_signal(signal.SIGINT)
                try:
                    child.wait(timeout=12)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()


if __name__ == '__main__':
    try:
        sys.exit(run(json.loads(sys.argv[1])))
    except Exception as error:
        print('Tuner capture failed: %s' % error, file=sys.stderr, flush=True)
        sys.exit(1)
