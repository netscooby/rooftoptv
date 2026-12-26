"""Adaptive admission/manifest regressions; real media is covered by quality_web_acceptance.js."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT=Path(__file__).resolve().parents[2]
class QualityTests(unittest.TestCase):
    def setUp(self):
        (ROOT/'tools/test/.work').mkdir(exist_ok=True)
        self.temp=tempfile.TemporaryDirectory(dir=ROOT/'tools/test/.work');self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        spec=importlib.util.spec_from_file_location('quality_server',ROOT/'server/server.py')
        self.s=importlib.util.module_from_spec(spec)
        with patch.dict(os.environ,ROOFTOPTV_CONFIG=str(self.root/'config.json')):spec.loader.exec_module(self.s)
        self.s.cfg.update(tuners=8,use_vaapi=True,playback_rendition_limit=4)
        self.s._cc_flag=[]

    def test_startup_defaults_save_validation_and_reset(self):
        self.assertIs(self.s.DEFAULTS['fast_start'], False)
        view = {i['key']: i for i in self.s.config_view()['items']}
        self.assertIs(view['fast_start']['value'], False)
        self.assertEqual(view['fast_start']['type'], 'bool')
        self.assertFalse(view['fast_start']['restart'])
        self.assertNotIn('startup_analysis_seconds', view)
        reply, code = self.s.config_save({'fast_start': True})
        self.assertEqual(code, 200)
        self.assertIs(self.s.cfg['fast_start'], True)
        saved = (self.root / 'config.json').read_bytes()
        for value in (0, 1, 'true', 'false', [], {}, 2.5):
            with self.subTest(value=value):
                self.assertEqual(self.s.config_save({'fast_start': value})[1], 400)
                self.assertEqual((self.root / 'config.json').read_bytes(), saved)
        self.assertEqual(self.s.config_save({'startup_analysis_seconds': 10})[1], 400)
        self.assertEqual(self.s.config_save({'startup_mode': 'fast'})[1], 400)
        self.assertEqual(self.s.config_save({'fast_start': None})[1], 200)
        self.assertIs(self.s.cfg['fast_start'], False)
        self.assertNotIn('fast_start', json.loads((self.root / 'config.json').read_text()))
        self.s.cfg.update(startup_mode='fast', startup_analysis_seconds=10)
        self.assertEqual(self.s.live_startup_policy('http://fixture/atsc1')['mode'], 'compatible')

    def test_fast_only_adds_analysis_to_live_cpu_gpu_and_adaptive_commands(self):
        url = 'http://fixture/atsc1'
        for gpu in (False, True):
            for adaptive in (False, True) if gpu else (False,):
                for profile in ('live', 'mv', 'rec'):
                    with self.subTest(gpu=gpu, adaptive=adaptive, profile=profile):
                        self.s.cfg.update(use_vaapi=gpu, fast_start=False)
                        def command():
                            return (self.s.build_adaptive_ffmpeg(url, str(self.root), True, profile, False)
                                    if adaptive else self.s.build_ffmpeg(url, str(self.root), profile=profile))
                        baseline = command()
                        self.s.cfg.update(fast_start=True)
                        fast = command()
                        if profile == 'rec':
                            self.assertEqual(fast, baseline)
                        else:
                            at = fast.index('-analyzeduration')
                            self.assertLess(at, fast.index('-i'))
                            self.assertEqual(fast[at + 1], '2000000')
                            self.assertEqual(fast[:at] + fast[at + 2:], baseline)
                            self.assertNotIn('-probesize', fast)
                            self.assertNotIn('-fpsprobesize', fast)

    def test_fast_does_not_change_nextgen_or_explicit_compatible_retry(self):
        url = 'http://fixture/nextgen'
        self.s.nextgen_source_urls.add(url)
        baseline = self.s.build_ffmpeg(url, str(self.root))
        self.s.cfg.update(fast_start=True)
        self.assertEqual(self.s.build_ffmpeg(url, str(self.root)), baseline)
        self.assertEqual(self.s.live_startup_policy(url)['mode'], 'compatible')
        retry = {'mode': 'compatible', 'analysis_seconds': None, 'fallback': True}
        self.assertNotIn('-analyzeduration', self.s.build_ffmpeg('http://fixture/atsc1',
            str(self.root), startup_policy=retry))
        self.s.cfg['fast_start'] = 'true'  # invalid manually edited config fails safe
        self.assertEqual(self.s.live_startup_policy('http://fixture/atsc1')['mode'], 'compatible')

    def test_bitrate_units_normalize_legacy_settings_without_changing_rate(self):
        self.assertEqual(self.s.DEFAULTS['video_bitrate'],'6000k')
        for value,expected in (('6M','6000k'),('6.125M','6125k'),('2500K','2500k'),
                               ('192k','192k'),('2.500m','2500k'),('0.125k','0.125k'),
                               ('99999M','99999000k')):
            with self.subTest(value=value):
                clean=self.s.config_validate('bitrate',None,value)
                self.assertEqual(clean,expected)
                self.assertEqual(self.s.config_validate('bitrate',None,clean),clean)
                self.assertEqual(self.s.playback_bitrate(clean),self.s.playback_bitrate(value))
        with self.assertRaises(ValueError):self.s.config_validate('bitrate',None,'6000')

    def test_existing_megabit_setting_displays_as_k_and_saves_canonical_units(self):
        config=self.root/'config.json'
        config.write_text(json.dumps({'video_bitrate':'6M','mv_bitrate':'2.5M'}))
        before=config.read_bytes()
        items={item['key']:item for item in self.s.config_view()['items']}
        self.assertEqual(items['video_bitrate']['value'],'6000k')
        self.assertEqual(items['video_bitrate']['default'],'6000k')
        self.assertEqual(items['mv_bitrate']['value'],'2500k')
        self.assertEqual(config.read_bytes(),before)
        reply,code=self.s.config_save({'video_bitrate':'6M','mv_bitrate':'2500k'})
        self.assertEqual(code,200)
        self.assertEqual(json.loads(config.read_text())['video_bitrate'],'6000k')
        self.assertEqual(self.s.cfg['video_bitrate'],'6000k')
        command=self.s.build_ffmpeg('http://fixture',str(self.root))
        self.assertEqual(command[command.index('-b:v')+1],'6000k')

    def test_startup_reads_legacy_megabit_units_as_k(self):
        config=self.root/'legacy.json';config.write_text('{"video_bitrate":"6M"}')
        spec=importlib.util.spec_from_file_location('legacy_rate_server',ROOT/'server/server.py')
        runtime=importlib.util.module_from_spec(spec)
        with patch.dict(os.environ,ROOFTOPTV_CONFIG=str(config)):spec.loader.exec_module(runtime)
        self.assertEqual(runtime.cfg['video_bitrate'],'6000k')
        self.assertEqual(json.loads(config.read_text())['video_bitrate'],'6M')

    def test_capacity_follows_tuner_owner_and_preserves_multiview(self):
        claims=[self.s.claim_tuner('live',str(i)) for i in range(6)]
        self.assertEqual([self.s.reserve_playback_rendition(t,'live') for t in claims[:5]],[True]*4+[False])
        self.assertFalse(self.s.reserve_playback_rendition(claims[5],'mv'))
        self.s.release_tuner('live','0',claims[0])
        next_claim=self.s.claim_tuner('live','next')
        self.assertTrue(self.s.reserve_playback_rendition(next_claim,'live'))
        self.assertEqual(len(self.s.tuner_claims),6)

    def test_disabled_and_unmeasured_software_path_stay_single_quality(self):
        self.s.cfg['playback_rendition_limit']=0
        token=self.s.claim_tuner('live','a')
        self.assertFalse(self.s.reserve_playback_rendition(token,'live'))
        self.s.cfg.update(playback_rendition_limit=4,use_vaapi=False)
        self.assertFalse(self.s.reserve_playback_rendition(self.s.claim_tuner('live','b'),'live'))

    def test_cpu_profiles_keep_keyframes_at_hls_time_boundaries(self):
        # Scene cuts and 60 fps inputs need a time boundary in addition to a GOP
        # frame limit; otherwise a nominal four-second segment can last six.
        self.s.cfg.update(use_vaapi=False, segment_seconds=4)
        for profile, seconds in [('live', 4), ('mv', 4), ('rec', 6)]:
            with self.subTest(profile=profile):
                command = self.s.build_ffmpeg('http://fixture', str(self.root), profile=profile)
                self.assertEqual(command[command.index('-hls_time') + 1], str(seconds))
                self.assertEqual(command[command.index('-force_key_frames') + 1],
                                 'expr:gte(t,n_forced*%d)' % seconds)
                self.assertEqual(command[command.index('-c:v') + 1], 'libx264')
        # Hardware paths retain their existing encoder policy.
        self.s.cfg['use_vaapi'] = True
        self.assertNotIn('-force_key_frames', self.s.build_ffmpeg('http://fixture', str(self.root)))

    def test_multiview_auto_retention_uses_server_tile_ceiling(self):
        self.assertIsNone(self.s.DEFAULTS['mv_dvr_minutes'])
        for maximum,tuners,tiles,minutes in ((4,4,4,30),(3,4,3,40),(2,4,2,60),(4,2,2,60),(8,8,4,30),(1,4,1,120)):
            with self.subTest(maximum=maximum,tuners=tuners):
                self.s.cfg.update(max_streams=maximum,tuners=tuners,dvr_minutes=120)
                self.assertEqual(self.s.multiview_capacity(),tiles)
                self.assertEqual(self.s.multiview_rewind_minutes(),minutes)

    def test_both_multiview_encode_paths_use_30_minutes_by_default(self):
        for gpu in (False,True):
            self.s.cfg['use_vaapi']=gpu
            command=self.s.build_ffmpeg('http://fixture',str(self.root),True,'mv')
            self.assertEqual(command[command.index('-hls_list_size')+1],'450')
        command=self.s.build_adaptive_ffmpeg('http://fixture',str(self.root),True,'mv',False)
        self.assertEqual(command[command.index('-hls_list_size')+1],'450')

    def test_explicit_multiview_override_survives_live_retention_changes(self):
        self.s.cfg['mv_dvr_minutes']=3
        for live in (120,240):
            self.s.cfg['dvr_minutes']=live
            self.assertEqual(self.s.multiview_rewind_minutes(),3)
            for command in (self.s.build_ffmpeg('http://fixture',str(self.root),True,'mv'),
                            self.s.build_adaptive_ffmpeg('http://fixture',str(self.root),True,'mv',False)):
                self.assertEqual(command[command.index('-hls_list_size')+1],'45')
        self.s.cfg['mv_dvr_minutes']=None
        self.assertEqual(self.s.multiview_rewind_minutes(),60)

    def test_saved_override_and_absent_or_null_auto_survive_config_reload(self):
        for saved,expected in (({},30),({'mv_dvr_minutes':None},30),({'mv_dvr_minutes':7.5},7.5)):
            (self.root/'config.json').write_text(json.dumps(saved))
            spec=importlib.util.spec_from_file_location('retention_reload',ROOT/'server/server.py')
            runtime=importlib.util.module_from_spec(spec)
            with patch.dict(os.environ,ROOFTOPTV_CONFIG=str(self.root/'config.json')):spec.loader.exec_module(runtime)
            self.assertEqual(runtime.multiview_rewind_minutes(),expected)

    def test_active_tile_count_does_not_shrink_the_window(self):
        for count in (1,2,4):
            self.s.streams.clear()
            self.s.streams.update({str(n):{'viewers':{str(n):{}}} for n in range(count)})
            self.assertEqual(self.s.multiview_rewind_minutes(),30)

    def test_setting_change_only_changes_new_command_not_running_capture(self):
        old=self.s.build_ffmpeg('http://fixture',str(self.root),True,'mv')
        active={'command':old,'viewers':{'one':{}}}
        self.s.streams['fixture']=active
        with patch.object(self.s.subprocess,'Popen') as spawn:
            response,code=self.s.config_save({'dvr_minutes':240})
        self.assertEqual(code,200,response);spawn.assert_not_called()
        self.assertIs(self.s.streams['fixture'],active)
        self.assertEqual(old[old.index('-hls_list_size')+1],'450')
        new=self.s.build_ffmpeg('http://fixture',str(self.root),True,'mv')
        self.assertEqual(new[new.index('-hls_list_size')+1],'900')

    def test_single_view_and_recording_retention_are_unchanged(self):
        for build in (lambda profile:self.s.build_ffmpeg('http://fixture',str(self.root),True,profile),
                      lambda profile:self.s.build_adaptive_ffmpeg('http://fixture',str(self.root),True,profile,False)):
            for profile,expected in (('live','1800'),('rec','0')):
                command=build(profile)
                self.assertEqual(command[command.index('-hls_list_size')+1],expected)

    def test_fractional_retention_and_existing_segment_floor(self):
        self.s.cfg.update(dvr_minutes=5,max_streams=4,tuners=4)
        self.assertEqual(self.s.multiview_rewind_minutes(),1.25)
        self.s.cfg['mv_dvr_minutes']=0
        for command in (self.s.build_ffmpeg('http://fixture',str(self.root),True,'mv'),
                        self.s.build_adaptive_ffmpeg('http://fixture',str(self.root),True,'mv',False)):
            self.assertEqual(command[command.index('-hls_list_size')+1],'6')

    def test_invalid_multiview_override_is_rejected_before_ffmpeg_launch(self):
        for value in (-1,True,'30',float('inf'),float('nan')):
            self.s.cfg['mv_dvr_minutes']=value
            with self.subTest(value=value),self.assertRaisesRegex(ValueError,'mv_dvr_minutes'):
                self.s.build_ffmpeg('http://fixture',str(self.root),True,'mv')

    def test_temporary_http_open_failure_is_not_encoder_failure(self):
        proc=Mock();proc.poll.return_value=8
        source={'dir':str(self.root),'proc':proc}
        log=self.root/'ffmpeg.log'
        for status in (408,429,500,503,504):
            log.write_text('[http @ test] HTTP error %d Service Unavailable\nError opening input files\n' % status)
            self.assertTrue(self.s.transient_capture_input_failure(source))
        for text in ('HTTP error 403 Forbidden\nError opening input files\n',
                     'HTTP error 503 Service Unavailable\n',
                     'Failed to initialise VAAPI connection\n',
                     'HTTP error 503 Service Unavailable\nError opening input files\n\nRooftop TV capture attempt 1\nEncoder failed\n',
                     'Encoder header buffer overflow\n', ''):
            log.write_text(text)
            self.assertFalse(self.s.transient_capture_input_failure(source))
        log.write_text('HTTP error 503 Service Unavailable\nError opening input files\n')
        log.write_text('earlier log\n'*10000+log.read_text())
        self.assertTrue(self.s.transient_capture_input_failure(source))
        proc.poll.return_value=None
        self.assertFalse(self.s.transient_capture_input_failure(source))
        proc.poll.return_value=8;log.unlink()
        self.assertFalse(self.s.transient_capture_input_failure(source))

    def test_encoder_retry_policy_preserves_only_explicit_source_failures(self):
        # Exercise actual admission/launch policy without platform symlink support.
        old=Mock();old.poll.return_value=8;new=Mock();new.poll.return_value=None
        previous={'adaptive':True,'proc':old,'dir':str(self.root),'started':1,'viewers':{}}
        self.s.cfg['hls_dir']=str(self.root)
        for log,expected in [('HTTP error 503 Service Unavailable\nError opening input files\n',True),
                             ('Encoder header buffer overflow\n',False)]:
            (self.root/'ffmpeg.log').write_text(log)
            self.s.tuner_claims.clear();self.s.streams.clear()
            def launch(key,url,captions=None,profile='live',claim=None,startup_policy=None):
                self.s.reserve_playback_rendition(claim,profile)
                return new,str(self.root/'generation')
            with patch.object(self.s,'launch',side_effect=launch),patch.object(self.s.os,'symlink'),patch.object(self.s.os,'replace'),patch.object(self.s.threading,'Thread'):
                source=self.s.publish_stream('111.1','http://fixture','Test','live',True,previous)
            self.assertEqual(source['adaptive'],expected)

    def test_multiview_gets_full_capture_and_a_limited_playback_manifest(self):
        self.assertTrue(self.s.reserve_playback_rendition(self.s.claim_tuner('live','tile'),'mv'))
        self.media()
        with patch.object(self.s,'quality_frame_rate',return_value=59.94):
            self.assertTrue(self.s.publish_quality_manifest(str(self.root)))
        reply=self.s.quality_reply({'playlist':'/hls/tile/index.m3u8','lease_id':'unchanged'},str(self.root),'/hls/tile',True,True)
        self.assertEqual(reply['playlist'],'/hls/tile/medium/index.m3u8')
        self.assertEqual(reply['multivariant'],'/hls/tile/master-mv.m3u8')
        self.assertEqual(reply['full_quality_manifest'],'/hls/tile/master.m3u8')
        self.assertEqual(reply['lease_id'],'unchanged')
        limited=(self.root/'master-mv.m3u8').read_text()
        self.assertNotIn('./index.m3u8',limited)
        self.assertIn('medium/index.m3u8',limited)
        self.assertIn('low/index.m3u8',limited)

    def test_legacy_url_and_dvr_quality_remain_full(self):
        for profile in ('live','rec','mv'):
            command=self.s.build_adaptive_ffmpeg('http://fixture',str(self.root),True,profile,False)
            self.assertEqual(command.count('-i'),1)
            self.assertEqual(command[command.index('-b:v:0')+1],self.s.cfg['video_bitrate'])
            self.assertEqual(command[command.index('-b:a:0')+1],self.s.cfg['audio_bitrate'])
            self.assertIn('v:0,a:0,name:.,ccgroup:cc v:1,a:1,name:medium,ccgroup:cc v:2,a:2,name:low,ccgroup:cc',command)
            self.assertIn('-force_key_frames',command)
            if profile == 'mv':
                self.assertEqual(int(command[command.index('-hls_list_size')+1]),
                                 max(6,int(self.s.multiview_rewind_minutes()*60/self.s.cfg['segment_seconds'])))
        legacy=self.s.build_ffmpeg('http://fixture',str(self.root))
        self.assertNotIn('-var_stream_map',legacy)
        self.assertEqual(legacy[-1],str(self.root/'index.m3u8'))

    def test_caption_declarations_survive_normal_and_fixed_quality_masters(self):
        self.media()
        p=self.root/'enc-master.m3u8'
        text=p.read_text().replace('#EXTM3U\n', '#EXTM3U\n#EXT-X-MEDIA:TYPE=CLOSED-CAPTIONS,GROUP-ID="cc",NAME="CC1",INSTREAM-ID="CC1"\n')
        text=text.replace('CODECS=', 'CLOSED-CAPTIONS="cc",CODECS=')
        p.write_text(text)
        with patch.object(self.s,'quality_frame_rate',return_value=29.97):
            self.assertTrue(self.s.publish_quality_manifest(str(self.root)))
        for name,count in [('master.m3u8',3),('master-mv.m3u8',2),('single.m3u8',1),('single-mv.m3u8',1)]:
            result=(self.root/name).read_text()
            self.assertIn('INSTREAM-ID="CC1"',result)
            self.assertEqual(result.count('#EXT-X-STREAM-INF:'),count)
            self.assertEqual(result.count('CLOSED-CAPTIONS="cc"'),count)
            if name.startswith('single'):
                self.assertNotIn('FRAME-RATE=',result)
        self.assertIn('\n./index.m3u8\n',(self.root/'single.m3u8').read_text())
        self.assertIn('\nmedium/index.m3u8\n',(self.root/'single-mv.m3u8').read_text())

    def test_no_cea_declaration_when_disabled_or_nextgen(self):
        self.s.nextgen_source_urls.add('http://fixture/v111.1')
        for url,captions in [('http://fixture',False),('http://fixture/v111.1',True)]:
            command=self.s.build_adaptive_ffmpeg(url,str(self.root),captions,'live',False)
            self.assertNotIn('-cc_stream_map',command)

    def test_source_capacity_error_is_specific_and_only_for_dead_capture(self):
        self.s.nextgen_source_urls.add('http://fixture/v111.1')
        process=Mock();process.poll.return_value=8
        source={'proc':process,'dir':str(self.root)}
        (self.root/'ffmpeg.log').write_text('HTTP 503; 805 All Tuners In Use; Error opening input')
        self.assertEqual(self.s.capture_capacity_failure(source,'http://fixture/v111.1').reason,'no_nextgen_tuner')
        self.assertEqual(self.s.capture_capacity_failure(source,'http://fixture/v11.1').reason,'no_tuner')
        process.poll.return_value=None
        self.assertIsNone(self.s.capture_capacity_failure(source,'http://fixture/v111.1'))
        process.poll.return_value=8
        (self.root/'ffmpeg.log').write_text('805 All Tuners In Use\nRooftop TV capture attempt 2\nHTTP 503 Error opening input')
        self.assertIsNone(self.s.capture_capacity_failure(source,'http://fixture/v111.1'))

    def test_already_low_configuration_has_no_larger_low_rendition(self):
        self.s.cfg['video_bitrate']='900k'
        self.assertFalse(self.s.reserve_playback_rendition(self.s.claim_tuner('live','small'),'live'))
        self.s.cfg.update(video_bitrate='6M',audio_bitrate='64k')
        command=self.s.build_adaptive_ffmpeg('http://fixture',str(self.root),True,'live',False)
        self.assertEqual(command[command.index('-b:a:1')+1],'64000')

    def media(self,recording=False):
        (self.root/'low').mkdir(); (self.root/'medium').mkdir()
        for directory, size in ((self.root,4000),(self.root/'medium',2400),(self.root/'low',800)):
            (directory/'seg_0.ts').write_bytes(b'x'*size)
            (directory/'index.m3u8').write_text('#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:0\n#EXTINF:4,\nseg_0.ts\n')
        high='././index.m3u8' if recording else './index.m3u8'
        medium='./medium/index.m3u8' if recording else 'medium/index.m3u8'
        low='./low/index.m3u8' if recording else 'low/index.m3u8'
        (self.root/'enc-master.m3u8').write_text('#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=6811200,RESOLUTION=1280x720,CODECS="avc1.640c20,mp4a.40.2"\n'+high+'\n#EXT-X-STREAM-INF:BANDWIDTH=2900000,RESOLUTION=1280x720,CODECS="avc1.640c20,mp4a.40.2"\n'+medium+'\n#EXT-X-STREAM-INF:BANDWIDTH=1130800,RESOLUTION=640x360,CODECS="avc1.640c1f,mp4a.40.2"\n'+low+'\n')

    def test_manifest_uses_actual_muxed_bytes_and_generated_rate(self):
        self.media();owner={}
        self.s.cfg['mv_height']=400
        with patch.object(self.s,'quality_frame_rate',return_value=60000/1001) as probe:
            self.assertTrue(self.s.update_quality_manifest(owner,str(self.root)))
            self.assertEqual(probe.call_count,3)
            self.assertTrue(self.s.update_quality_manifest(owner,str(self.root)))
            self.assertEqual(probe.call_count,3)
        text=(self.root/'master.m3u8').read_text()
        self.assertIn('BANDWIDTH=8000',text)
        self.assertIn('AVERAGE-BANDWIDTH=8000,FRAME-RATE=59.940',text)
        self.assertIn('BANDWIDTH=1600',text)
        self.assertIn('CODECS="avc1.640c1f,mp4a.40.2"',text)
        self.assertFalse(owner['quality_publishing'])
        limited=(self.root/'master-mv.m3u8').read_text()
        self.assertNotIn('./index.m3u8',limited)
        self.assertIn('low/index.m3u8',limited)

    def test_recording_pinned_cwd_paths_are_normalized(self):
        self.media(recording=True)
        with patch.object(self.s,'quality_frame_rate',return_value=29.97):
            self.assertTrue(self.s.publish_quality_manifest(str(self.root)))
        text=(self.root/'master.m3u8').read_text()
        self.assertIn('\n./index.m3u8\n',text)
        self.assertIn('\nlow/index.m3u8\n',text)
        self.assertNotIn('././',text)

    def test_shared_recording_metadata_probe_uses_parent_pinned_directory(self):
        with patch.object(self.s.subprocess,'run',return_value=Mock(stdout=b'{"streams":[{"r_frame_rate":"60000/1001"}]}')) as run:
            self.assertAlmostEqual(self.s.quality_frame_rate('/proc/self/fd/123/seg_00000.ts'),59.94,places=2)
        self.assertEqual(run.call_args.args[0][-1],'/proc/%d/fd/123/seg_00000.ts' % os.getpid())

    def test_late_low_does_not_block_primary_readiness_or_change_attachment(self):
        (self.root/'index.m3u8').write_text('#EXTM3U\n')
        source={'dir':str(self.root),'proc':Mock()};source['proc'].poll.return_value=None
        with patch.object(self.s.time,'sleep'):
            self.assertTrue(self.s.wait_ready(source,1))
        initial={'playlist':'/hls/test/index.m3u8','generation':'one','lease_id':'viewer'}
        pending=self.s.quality_reply(initial,str(self.root),'/hls/test',True)
        self.assertFalse(pending['quality_ready'])
        self.assertEqual(pending['playlist'],initial['playlist'])
        self.assertEqual(pending['lease_id'],'viewer')
        self.assertNotIn('multivariant',pending)
        (self.root/'master.m3u8').write_text('#EXTM3U\n')
        ready=self.s.quality_reply(initial,str(self.root),'/hls/test',True)
        self.assertEqual(ready['multivariant'],'/hls/test/master.m3u8')
        self.assertEqual(ready['generation'],'one')
        self.assertEqual(self.s.quality_reply(initial,str(self.root),'/hls/test',False),initial)

    def test_missing_media_or_failed_probe_preserves_existing_master(self):
        self.media();(self.root/'master.m3u8').write_text('previous verified master')
        (self.root/'low/seg_0.ts').unlink()
        with patch.object(self.s,'quality_frame_rate',return_value=60):
            self.assertFalse(self.s.publish_quality_manifest(str(self.root)))
        self.assertEqual((self.root/'master.m3u8').read_text(),'previous verified master')

if __name__=='__main__':unittest.main()
