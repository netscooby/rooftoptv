import json, time, urllib.request, subprocess, os
B="http://127.0.0.1:8109/api/"
def call(path, method="GET", body=None, ip=None):
    h={"X-Real-IP":ip} if ip else {}
    data=None
    if body is not None: data=json.dumps(body).encode(); h["Content-Type"]="application/json"
    r=urllib.request.Request(B+path, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(r, timeout=60) as x: return x.status, json.load(x)
    except urllib.error.HTTPError as e: return e.code, json.load(e)
def probe(p):
    o=subprocess.run(["ffprobe","-v","error","-select_streams","v:0","-show_entries","stream=codec_name,width,height","-of","csv=p=0",p],capture_output=True,text=True).stdout.strip()
    return o
H=os.path.abspath(".work/hls")+"/"
# 1 live watch
print("watch 5.1", call("watch/5.1?sid=aaa","POST",ip="10.0.0.5"))
time.sleep(9)
print("live probe:", probe(H+"5_1/index.m3u8"))
# 2 multiview variants
print("watch mv 7.1", call("watch/7.1?sid=aaa&mv=1","POST",ip="10.0.0.5"))
time.sleep(9)
print("mv probe:", probe(H+"7_1_mv/index.m3u8"))
# 3 second viewer on same channel
print("watch 5.1 other device", call("watch/5.1?sid=bbb","POST",ip="10.0.0.9")[0])
s=call("status")[1]
print("sessions:", [(x["key"],[(v["sid"],v["ip"]) for v in x["viewers"]]) for x in s["sessions"]], s["tuners"])
call("stop/5.1?sid=aaa","POST")
print("after aaa leaves, 5.1 still running:", [x["key"] for x in call("status")[1]["sessions"]])
# 4 record now on 9.1
now=time.time()
st,r=call("dvr/record","POST",{"guide":"9.1","now":True,"ps":now-600,"pe":now+25,"t":"Test Show","st":"Pilot","d":"desc"})
print("record", st, r["item"]["id"], r["item"]["status"])
rid=r["item"]["id"]
time.sleep(5)
print("tuners now:", call("status")[1]["tuners"], "recordings:", [(x["id"],x["running"]) for x in call("status")[1]["recordings"]])
# duplicate
print("dup:", call("dvr/record","POST",{"guide":"9.1","ps":now-600,"pe":now+25})[1].get("existing"))
# extend
print("extend:", call("dvr/extend/%s?min=1"%rid,"POST")[0])
time.sleep(18)
open("rid.txt","w").write(rid)
