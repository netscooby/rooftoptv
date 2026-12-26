"""Retrieve validated private debug-app incident snapshots after an event without stopping playback."""
import argparse, io, json, re, subprocess, tarfile, time
from pathlib import Path
p=argparse.ArgumentParser(description=__doc__)
p.add_argument('serial'); p.add_argument('output',type=Path); p.add_argument('--adb',default='adb')
a=p.parse_args()
base=[a.adb,'-s',a.serial,'exec-out','run-as','com.netscooby.rooftoptv']
names=subprocess.check_output(base+['ls','files/playback-incidents'],timeout=30).decode().split()
ids=sorted({n.removesuffix('.bak') for n in names if re.fullmatch(r'[0-9]{13}-[0-9a-f]{8}\.json(?:\.bak)?',n)})
reports={}
for name in ids:
    for attempt in range(3):
        for suffix in ('','.bak'):
            result=subprocess.run(base+['cat','files/playback-incidents/'+name+suffix],capture_output=True,timeout=30)
            try:
                assert result.returncode==0
                report=json.loads(result.stdout)
                assert report['id']+'.json'==name
                reports[name]=result.stdout
                break
            except (AssertionError, ValueError, KeyError): pass
        if name in reports: break
        time.sleep(.1)
    assert name in reports, 'Unable to read a consistent snapshot: '+name
with tarfile.open(a.output,'w') as t:
    for name,data in reports.items():
        member=tarfile.TarInfo('playback-incidents/'+name);member.size=len(data);member.mode=0o600
        t.addfile(member,io.BytesIO(data))
print('Saved',a.output,':',len(reports),'validated report(s)')
