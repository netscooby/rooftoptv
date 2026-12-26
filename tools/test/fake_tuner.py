import json, subprocess, sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
CH = [("5.1","WAAA",1,"testsrc2"),("5.2","WAAA-2",0,"smptebars"),("7.1","WBBB",1,"rgbtestsrc"),("9.1","WCCC",1,"testsrc"),("11.1","WDDD",1,"testsrc2"),("105.1","WAAA-NG",1,"testsrc2")]
class H(BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def j(self,o):
        b=json.dumps(o).encode(); self.send_response(200); self.send_header("Content-Type","application/json"); self.send_header("Content-Length",str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        if self.path=="/lineup.json":
            self.j([{"GuideNumber":g,"GuideName":n,"HD":hd,"VideoCodec":"HEVC" if float(g)>=100 else "MPEG2","AudioCodec":"AC4" if float(g)>=100 else "AC3","URL":"http://127.0.0.1:5555/auto/v"+g} for g,n,hd,_ in CH])
        elif self.path=="/lineup.m3u":
            t="#EXTM3U\n"
            for g,n,hd,_ in CH:
                t+='#EXTINF:-1 channel-id="%s" group-title="%s",%s\nhttp://127.0.0.1:5555/auto/v%s\n'%(g,"Favorites" if g in("9.1","5.1") else "",n,g)
            b=t.encode(); self.send_response(200); self.send_header("Content-Length",str(len(b))); self.end_headers(); self.wfile.write(b)
        elif self.path=="/discover.json": self.j({"DeviceAuth":"x"})
        elif self.path.startswith("/auto/v"):
            g=self.path[7:]; src=[c[3] for c in CH if c[0]==g][0]
            self.send_response(200); self.send_header("Content-Type","video/mpeg"); self.end_headers()
            p=subprocess.Popen(["ffmpeg","-loglevel","quiet","-re","-f","lavfi","-i",src+"=size=1920x1080:rate=30000/1001","-f","lavfi","-i","sine=frequency=440","-c:v","mpeg2video","-b:v","6M","-c:a","ac3","-f","mpegts","-"],stdout=subprocess.PIPE)
            try:
                while True:
                    d=p.stdout.read(65536)
                    if not d: break
                    self.wfile.write(d)
            except Exception: pass
            finally: p.kill()
        else: self.send_response(404); self.end_headers()
ThreadingHTTPServer(("127.0.0.1",5555),H).serve_forever()
