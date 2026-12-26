import json, time, urllib.request, subprocess, os
exec(open("backend_part1.py").read().split("# 1 live watch")[0])
rid=open("rid.txt").read()
print("stop:", call("dvr/cancel/%s"%rid,"POST"))
time.sleep(4)
d=call("dvr")[1]
it=[i for i in d["items"] if i["id"]==rid][0]
print("item:", {k:it[k] for k in ("status","dur","bytes","note","url") if k in it})
p=os.path.abspath(".work/rec")+"/%s/index.m3u8"%rid
t=open(p).read(); print("playlist type EVENT:", "EVENT" in t, " ENDLIST:", "#EXT-X-ENDLIST" in t, " segments:", t.count("#EXTINF"))
print("probe:", probe(p).split()[0])
print("meta.json exists:", os.path.exists(os.path.dirname(p)+"/meta.json"))
print("tuners:", call("status")[1]["tuners"])
# schedule a future program, cancel it, schedule another
now=time.time()
st,r=call("dvr/record","POST",{"guide":"7.1","ps":now+3600,"pe":now+7200,"t":"Future","post":30})
it=r["item"]; print("future:", st, it["status"], "start in %ds"%(it["start"]-now), "end-pe =%ds"%(it["end"]-it["pe"]))
print("cancel scheduled:", call("dvr/cancel/%s"%it["id"],"POST")[0], len([i for i in call("dvr")[1]["items"] if i["status"]=="scheduled"]))
# ended program rejected
print("ended rejected:", call("dvr/record","POST",{"guide":"7.1","ps":now-7200,"pe":now-3600}))
# capacity: 5 overlapping future recordings on 4 tuners
res=[call("dvr/record","POST",{"guide":g,"ps":now+3600,"pe":now+7200,"t":"cap "+g})[0] for g in ["5.1","5.2","7.1","9.1","11.1"]]
print("capacity results:", res)
for i in call("dvr")[1]["items"]:
    if i["status"]=="scheduled": call("dvr/cancel/%s"%i["id"],"POST")
# delete recording
print("delete:", call("dvr/delete/%s"%rid,"POST")[0], os.path.exists(os.path.dirname(p)))
