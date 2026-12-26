"""Isolated broadcast quality benchmark. Never deploys or changes the running service."""
import argparse
import concurrent.futures
import importlib.util
import json
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time
import urllib.request


SERVER_RUNTIME = None
SERVER_PROFILE = "live"

def candidate_command(url, directory, config, adaptive):
    if SERVER_RUNTIME is not None:
        return SERVER_RUNTIME.build_adaptive_ffmpeg(url, str(directory), config.get("captions", True), SERVER_PROFILE, False) if adaptive else SERVER_RUNTIME.build_ffmpeg(url, str(directory), profile=SERVER_PROFILE)
    # Shared decode, deinterlace and trim. Both encoders receive the same timed frames.
    seg = int(config.get('segment_seconds', 4))
    upload = 'format=nv12,hwupload,' if not config.get('hw_decode', False) else ''
    common = upload + 'deinterlace_vaapi=auto=1'
    if config.get('captions', True):
        common = 'trim=start_frame=4,' + common
    command = ['ffmpeg','-hide_banner','-loglevel','warning','-nostdin','-init_hw_device',
               'vaapi=va:'+config.get('vaapi_device','/dev/dri/renderD128'),'-filter_hw_device','va',
               '-fflags','+genpts+discardcorrupt','-i',url]
    if adaptive:
        video = f'[0:v:0]{common},split=2[high][lo];[lo]scale_vaapi=w=-2:h=min(360\\,ih)[low]'
        audio = '[0:a:0]aresample=async=1:first_pts=0,asplit=2[ah][al]'
        command += ['-filter_complex',video+';'+audio,'-map','[high]','-map','[ah]','-map','[low]','-map','[al]',
                    '-c:v','h264_vaapi','-b:v:0',config.get('video_bitrate','6M'),'-maxrate:v:0',config.get('video_bitrate','6M'),
                    '-b:v:1','900k','-maxrate:v:1','900k','-c:a','aac','-b:a:0',config.get('audio_bitrate','192k'),
                    '-b:a:1','128k','-ac','2','-bf','2',
                    '-force_key_frames',f'expr:gte(t,n_forced*{seg})','-f','hls','-hls_time',str(seg),'-hls_list_size','10',
                    '-hls_flags','independent_segments+program_date_time+temp_file',
                    '-var_stream_map','v:0,a:0,name:. v:1,a:1,name:low','-master_pl_name','master.m3u8',
                    '-master_pl_publish_rate','1','-hls_segment_filename',str(directory/'%v/seg_%d.ts'),str(directory/'%v/index.m3u8')]
    else:
        command += ['-vf',common,'-c:v','h264_vaapi','-b:v',config.get('video_bitrate','6M'),'-maxrate',config.get('video_bitrate','6M'),
                    '-bf','2','-g',str(seg*30),'-keyint_min',str(seg*30),'-c:a','aac','-b:a',config.get('audio_bitrate','192k'),
                    '-ac','2','-af','aresample=async=1:first_pts=0','-f','hls','-hls_time',str(seg),'-hls_list_size','10',
                    '-hls_flags','independent_segments+program_date_time+temp_file',
                    '-hls_segment_filename',str(directory/'seg_%d.ts'),str(directory/'index.m3u8')]
    return command


def probe(path):
    result = subprocess.run(['ffprobe','-v','error','-show_streams','-show_format','-of','json',str(path)],
                            capture_output=True,timeout=15,check=True)
    return json.loads(result.stdout)


def run_case(config, lineup, channels, adaptive, root, seconds):
    processes, logs, state = [], [], []
    started = time.monotonic()
    max_rss = [0] * len(channels)
    cpu_ticks = [0] * len(channels)
    try:
        for guide in channels:
            directory = root / guide.replace('.','_'); directory.mkdir()
            if SERVER_RUNTIME is None: (directory/'low').mkdir()
            log = (directory/'ffmpeg.log').open('w'); logs.append(log)
            proc = subprocess.Popen(candidate_command(lineup[guide]['url'],directory,config,adaptive),
                                    stdout=log,stderr=log,start_new_session=True)
            processes.append(proc)
            state.append(dict(channel=guide, firstHigh=None, firstLow=None, directory=str(directory)))
        until = started + seconds
        while time.monotonic() < until:
            elapsed = time.monotonic()-started
            for index, (record, process) in enumerate(zip(state,processes)):
                try:
                    stat=Path('/proc/%s/stat' % process.pid).read_text().rsplit(')',1)[1].split()
                    cpu_ticks[index]=int(stat[11])+int(stat[12])
                    rss=next(x for x in Path('/proc/%s/status' % process.pid).read_text().splitlines() if x.startswith('VmRSS:'))
                    max_rss[index]=max(max_rss[index],int(rss.split()[1]))
                except (OSError, StopIteration): pass
                directory=Path(record['directory'])
                if record['firstHigh'] is None and (directory/'index.m3u8').exists(): record['firstHigh']=elapsed
                if record['firstLow'] is None and (directory/'low/index.m3u8').exists(): record['firstLow']=elapsed
                if process.poll() is not None: raise RuntimeError((directory/'ffmpeg.log').read_text()[-3000:])
            time.sleep(.05)
    finally:
        for process in processes:
            if process.poll() is None: process.send_signal(signal.SIGINT)
        for process in processes:
            try: process.wait(8)
            except subprocess.TimeoutExpired: process.kill(); process.wait()
        for log in logs: log.close()
    for index, record in enumerate(state):
        record['cpuCorePercent']=cpu_ticks[index]/os.sysconf('SC_CLK_TCK')/seconds*100
        record['peakRSSMiB']=max_rss[index]/1024
        directory=Path(record['directory'])
        record['master']=(directory/'master.m3u8').read_text() if (directory/'master.m3u8').exists() else None
        record['variants']={}
        for variant in ('.','medium','low') if adaptive and SERVER_RUNTIME else ('.','low') if adaptive else ('.',):
            playlist=directory/variant/'index.m3u8'
            text=playlist.read_text()
            names=[x for x in text.splitlines() if x and not x.startswith('#')]
            record['variants'][variant]={'playlist':text,'segments':[probe(directory/variant/name) for name in names[:2]]}
        record['log']=(directory/'ffmpeg.log').read_text()[-3000:]
    return state


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--config',default='/etc/rooftoptv/config.json')
    parser.add_argument('--output',required=True)
    parser.add_argument('--seconds',type=int,default=35)
    parser.add_argument('--channels',nargs='+',default=['11.1','17.1','5.1','50.1'])
    parser.add_argument('--adaptive',action='store_true')
    parser.add_argument('--server-code')
    parser.add_argument('--profile',choices=('live','mv'),default='live')
    args=parser.parse_args()
    status=json.load(urllib.request.urlopen('http://127.0.0.1:8108/api/status',timeout=5))
    if status['sessions'] or status['recordings']: raise SystemExit('STOP: active Rooftop TV viewers/recordings')
    config=json.load(open(args.config))
    os.environ['ROOFTOPTV_CONFIG']=args.config
    global SERVER_RUNTIME, SERVER_PROFILE
    SERVER_PROFILE=args.profile
    if args.server_code:
        spec=importlib.util.spec_from_file_location('quality_runtime',args.server_code)
        SERVER_RUNTIME=importlib.util.module_from_spec(spec); spec.loader.exec_module(SERVER_RUNTIME)
    host=config.get('tuner_host','hdhomerun.local')
    raw=json.load(urllib.request.urlopen('http://'+host+'/lineup.json',timeout=5))
    lineup={c['GuideNumber']:{'url':c['URL']} for c in raw}
    output=Path(args.output); output.mkdir(exist_ok=True)
    report={'adaptive':args.adaptive,'seconds':args.seconds,'channels':args.channels}
    report['runs']=run_case(config,lineup,args.channels,args.adaptive,output,args.seconds)
    (output/'report.json').write_text(json.dumps(report,indent=2))
    print(json.dumps({'report':str(output/'report.json'),'firstSegments':[{'channel':r['channel'],'high':r['firstHigh'],'low':r['firstLow']} for r in report['runs']]}))

if __name__=='__main__': main()
