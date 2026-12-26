#!/usr/bin/env bash
# Test stack with a FAKE tuner (ffmpeg test patterns), the real server.py, and a dev web server on :8108.
#   ./stack.sh start | stop | status
# Software x264 is used (no GPU needed). Needs ffmpeg, python3. UI tests additionally need node + playwright.
cd "$(dirname "$0")"; W=$PWD/.work; mkdir -p $W/hls $W/rec
case "${1:-start}" in
 start)
  ./stack.sh stop >/dev/null 2>&1
  cat > $W/cfg.json <<CFG
{"tuner_host":"127.0.0.1:5555","port":8109,"hls_dir":"$W/hls","use_vaapi":false,"captions":false,
 "recordings_dir":"$W/rec","recordings_require_mount":false,"state_file":"$W/dvr.json","video_bitrate":"2M","tuners":4,"max_streams":4}
CFG
  python3 - <<PY
import json,time
now=int(time.time()); base=now-now%1800-1800
g={ch:[{"s":base+i*1800,"e":base+(i+1)*1800,"t":"Show %s #%d"%(ch,i),"st":"Ep %d"%i,"d":"Description of show %d on %s"%(i,ch),"c":("sports" if (ch=="5.1" and i%3==0) or (ch=="9.1" and i==1) else "movie" if (ch=="11.1" and i==2) else "talk")} for i in range(12)] for ch in ["5.1","5.2","7.1","9.1","11.1"]}
json.dump({"updated":now,"channels":g,"info":{}},open("$W/hls/guide.json","w"))
PY
  nohup python3 fake_tuner.py > $W/tuner.log 2>&1 & echo $! > $W/tuner.pid
  ROOFTOPTV_CONFIG=$W/cfg.json nohup python3 -I ../../server/server.py > $W/server.log 2>&1 & echo $! > $W/server.pid
  nohup python3 dev_server.py > $W/dev.log 2>&1 & echo $! > $W/dev.pid
  sleep 3; echo "up: web http://127.0.0.1:8108/  api http://127.0.0.1:8109/api/info"; curl -s localhost:8109/api/info; echo ;;
 stop)
  for n in tuner server dev; do [ -f $W/$n.pid ] && kill $(cat $W/$n.pid) 2>/dev/null; rm -f $W/$n.pid; done; sleep 1 ;;
 status) for n in tuner server dev; do [ -f $W/$n.pid ] && kill -0 $(cat $W/$n.pid) 2>/dev/null && echo "$n running" || echo "$n stopped"; done ;;
esac
