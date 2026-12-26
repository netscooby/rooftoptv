import json, time, urllib.request, subprocess, os
exec(open("backend_part1.py").read().split("# 1 live watch")[0])
for g in ("11.1","9.1"): call("ping/%s?sid=ccc"%g,"POST")
call("ping/5.2?sid=ccc&mv=1","POST")
print("before:", sorted(x["key"] for x in call("status")[1]["sessions"]), call("status")[1]["tuners"])
now=time.time()
st,r=call("dvr/record","POST",{"guide":"7.1","now":True,"ps":now,"pe":now+300,"t":"Second rec"})
time.sleep(5)
s=call("status")[1]
print("after:", sorted(x["key"] for x in s["sessions"]), "recs", len(s["recordings"]), s["tuners"])
print("viewer retry while 2 recs+2 viewers:", call("watch/5.1?sid=ddd","POST")[0])
