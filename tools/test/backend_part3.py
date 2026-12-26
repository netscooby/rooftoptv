import json, time, urllib.request, subprocess, os
exec(open("backend_part1.py").read().split("# 1 live watch")[0])
# currently running: 5.1 (live) and 7.1 mv. Add two more viewers to fill 4 tuners
print(call("watch/9.1?sid=ccc","POST")[0], call("watch/5.2?sid=ccc&mv=1","POST")[0])
print("tuners:", call("status")[1]["tuners"])
print("5th viewer:", call("watch/11.1?sid=ccc","POST"))
now=time.time()
st,r=call("dvr/record","POST",{"guide":"11.1","now":True,"ps":now,"pe":now+120,"t":"Evict test"})
rid=r["item"]["id"]; time.sleep(5)
s=call("status")[1]
print("after record: sessions", sorted(x["key"] for x in s["sessions"]), "rec", [x["id"] for x in s["recordings"]], s["tuners"])
open("rid2.txt","w").write(rid)
