"""Disposable real-media server for quality acceptance; no installed service/config writes."""
import argparse
import gzip
import json
import mimetypes
import os
from pathlib import Path
import signal
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

parser=argparse.ArgumentParser(); parser.add_argument('--root',required=True)
parser.add_argument('--nextgen-tools',default='')
parser.add_argument('--listen',default='127.0.0.1')
parser.add_argument('--require-mount',default='')
args=parser.parse_args()
root=Path(args.root).resolve(); runtime=root/'acceptance'; runtime.mkdir(exist_ok=True)
installed=json.load(open('/etc/rooftoptv/config.json'))
config={k:installed[k] for k in ('tuner_host','use_vaapi','hw_decode','vaapi_device','captions','video_bitrate','audio_bitrate','segment_seconds','xmltv_file') if k in installed}
config.update(listen='127.0.0.1',port=18109,hls_dir=str(runtime/'hls'),recordings_dir=str(runtime/'recordings'),
              state_file=str(runtime/'dvr.json'),recordings_require_mount=False,dvr_min_free_gb=0,dvr_pad_start=0,dvr_pad_end=0,
              playback_rendition_limit=4)
if args.nextgen_tools:
    config.update(nextgen_tools_dir=args.nextgen_tools,hide_nextgen=False)
if args.require_mount:
    config.update(recordings_require_mount=True,recordings_mount=args.require_mount,
                  dvr_min_free_gb=installed.get('dvr_min_free_gb',5))
for name in ('hls','recordings'): (runtime/name).mkdir(exist_ok=True)
(runtime/'config.json').write_text(json.dumps(config))
env=dict(os.environ,ROOFTOPTV_CONFIG=str(runtime/'config.json'),PYTHONUNBUFFERED='1')
log=(runtime/'server.log').open('w')
backend=subprocess.Popen([sys.executable,str(root/'server.py')],env=env,stdout=log,stderr=log,start_new_session=True)

fault={'rate':0}

class Handler(BaseHTTPRequestHandler):
    protocol_version="HTTP/1.1"
    def log_message(self,*args):
        with (runtime/'requests.log').open('a') as f: f.write(self.command+' '+urllib.parse.urlsplit(self.path).path+'\n')
    def respond(self,code,data,kind):
        compressed='gzip' in self.headers.get('Accept-Encoding','') and kind=='application/json' and len(data)>1024
        if compressed: data=gzip.compress(data)
        self.close_connection=True
        self.send_response(code);
        if compressed:self.send_header('Content-Encoding','gzip')
        self.send_header('Connection','close'); self.send_header('Content-Type',kind); self.send_header('Content-Length',str(len(data)))
        self.send_header('Cache-Control','no-store'); self.end_headers()
        if self.command!='HEAD': self.wfile.write(data)
    def go(self):
        path=urllib.parse.urlsplit(self.path).path
        android=path.startswith('/android/')
        if path=='/__physical_tuners':
            try:
                rows=json.load(urllib.request.urlopen('http://'+config['tuner_host']+'/status.json',timeout=3))
                body={'used':sum(len(row)>1 for row in rows),'resources':[{'resource':row.get('Resource'),'active':len(row)>1,'channel':row.get('VctNumber','')} for row in rows]}
                self.respond(200,json.dumps(body).encode(),'application/json')
            except OSError:self.respond(503,b'{}','application/json')
            return
        if path=='/__quality_fault':
            query=urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            fault['rate']=max(0,int(query.get('bytes',['0'])[0]))
            self.respond(200,json.dumps(fault).encode(),'application/json'); return
        if android: path=path[len('/android'):]
        request_path=path+('?' + urllib.parse.urlsplit(self.path).query if urllib.parse.urlsplit(self.path).query else '')
        if path.startswith('/api/'):
            n=int(self.headers.get('Content-Length') or 0)
            data=self.rfile.read(n) if n else None
            request=urllib.request.Request('http://127.0.0.1:18109'+request_path,data=data,method=self.command,
                    headers={'Content-Type':'application/json','X-Real-IP':self.client_address[0]})
            try:
                with urllib.request.urlopen(request,timeout=40) as response: self.respond(response.status,response.read(),'application/json')
            except urllib.error.HTTPError as error: self.respond(error.code,error.read(),'application/json')
            except OSError: self.respond(503,b'{}','application/json')
            return
        filename=None
        for prefix, directory in (('/hls/',runtime/'hls'),('/rec/',runtime/'recordings')):
            if path.startswith(prefix): filename=directory/path[len(prefix):]
        if path=='/': filename=root/'index.html'
        if path=='/hls.min.js': filename=root/'hls.min.js'
        if filename is None or not filename.is_file(): self.respond(404,b'','text/plain'); return
        content=filename.read_bytes()
        if filename.name=='index.html': content=content.replace(b'https://cdn.jsdelivr.net/npm/hls.js@1.6.15/dist/hls.min.js',b'/hls.min.js')
        if android and filename.suffix=='.ts':
            import time
            self.send_response(200); self.send_header('Content-Type','video/mp2t'); self.send_header('Content-Length',str(len(content)));self.end_headers()
            try:
                for offset in range(0,len(content),32768):
                    block=content[offset:offset+32768]; self.wfile.write(block); self.wfile.flush()
                    if fault['rate']:time.sleep(len(block)/fault['rate'])
            except (BrokenPipeError,ConnectionResetError): pass
            return
        self.respond(200,content,'application/vnd.apple.mpegurl' if filename.suffix=='.m3u8' else 'video/mp2t' if filename.suffix=='.ts' else mimetypes.guess_type(str(filename))[0] or 'application/octet-stream')
    do_GET=go; do_POST=go; do_HEAD=go

server=ThreadingHTTPServer((args.listen,18886),Handler)
def stop(*args):
    backend.send_signal(signal.SIGTERM)
    try: backend.wait(20)
    except subprocess.TimeoutExpired: backend.kill(); backend.wait()
    log.close(); sys.exit(0)
signal.signal(signal.SIGTERM,stop); signal.signal(signal.SIGINT,stop)
try: server.serve_forever()
finally: stop()
