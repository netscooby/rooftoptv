"""NextGen worker, metadata and subtitle fixtures; no network, tuners or media tools."""
import importlib.util
import io
import json
import os
import subprocess
import sys
import time
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('nextgen_worker', ROOT/'server/nextgen.py')
n = importlib.util.module_from_spec(spec); spec.loader.exec_module(n)


def source_probe(transfer='bt709'):
    return {'format': {'start_time': '10'}, 'streams': [
        {'codec_type': 'video', 'codec_name': 'hevc', 'width': 1920, 'color_transfer': transfer}]}


def transport(xml, stamp=900000, counter=0):
    p = bytes([0x21 | ((stamp >> 29) & 14), stamp >> 22 & 255,
               (stamp >> 14 & 254) | 1, stamp >> 7 & 255, (stamp << 1 & 254) | 1])
    body = b'\x80\x80\x05'+p+xml
    pes = b'\0\0\1\xbd'+len(body).to_bytes(2, 'big')+body
    packets = []
    for offset in range(0, len(pes), 184):
        header = bytes([0x47, 0x40 if offset == 0 else 0, 0x39, 0x10 | counter])
        packets.append(header+pes[offset:offset+184].ljust(184, b'\xff'))
        counter = (counter+1) % 16
    return b''.join(packets)


class NextGenTests(unittest.TestCase):
    def setUp(self):
        (ROOT/'tools/test/.work').mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=ROOT/'tools/test/.work')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_source_metadata_selects_conversion_and_rejects_unknown(self):
        self.assertEqual(n.source_profile(source_probe()), 'format=nv12')
        self.assertIn('tonemapx', n.source_profile(source_probe('smpte2084')))
        for transfer in ('unknown', 'arib-std-b67', None):
            with self.assertRaises(ValueError):n.source_profile(source_probe(transfer))

    def test_same_http_input_is_probed_then_replayed_without_parent_environment_change(self):
        response = Mock(); response.read.return_value = b'initial TS bytes'
        response.read1.side_effect = [b'next TS bytes', b'']
        child = Mock(); child.poll.side_effect = [None, None, 0]; child.wait.return_value = 0
        child.stdin.write.side_effect = lambda data: len(data)
        metadata = Mock(stdout=json.dumps(source_probe()).encode())
        settings = {'tuner': 'tuner', 'tools': '/private', 'command': ['ffmpeg', '-i', 'http://tuner/auto/v111.1',
                    '-vf', n.FORMAT_MARKER+',hwupload'], 'directory': str(self.root)}
        before = dict(os.environ)
        with patch.object(n, 'private_environment', return_value={'PRIVATE': 'only'}), \
             patch.object(n.security, 'open_source', return_value=response) as opening, \
             patch.object(n.subprocess, 'run', return_value=metadata) as probing, \
             patch.object(n.subprocess, 'Popen', return_value=child) as starting, \
             patch.object(n.signal, 'signal'):
            self.assertEqual(n.run_worker(settings), 0)
        opening.assert_called_once_with('http://tuner/auto/v111.1', 'tuner', timeout=15)
        self.assertEqual(probing.call_args.kwargs['input'], b'initial TS bytes')
        command = starting.call_args.args[0]
        self.assertEqual(command[command.index('-i')+1], 'pipe:0')
        self.assertEqual(command[command.index('-vf')+1], 'format=nv12,hwupload')
        self.assertFalse(starting.call_args.kwargs.get('start_new_session', False))
        self.assertEqual([c.args[0] for c in child.stdin.write.call_args_list], [b'initial TS bytes', b'next TS bytes'])
        response.close.assert_called_once()
        self.assertEqual(dict(os.environ), before)

    def test_stop_closes_encoder_input_before_waiting(self):
        response = Mock(); response.read.return_value = b'initial'
        response.read1.side_effect = KeyboardInterrupt
        child = Mock(); child.poll.return_value = None; child.wait.return_value = 0
        child.stdin.closed = False; child.stdin.write.side_effect = lambda data: len(data)
        events = []
        child.stdin.close.side_effect = lambda: events.append('EOF')
        child.wait.side_effect = lambda **kw: events.append('wait') or 0
        settings = {'tuner': 'tuner', 'tools': '/tools', 'command': ['ffmpeg', '-i', 'http://tuner'], 'directory': str(self.root)}
        with patch.object(n, 'private_environment', return_value={}), \
             patch.object(n.security, 'open_source', return_value=response), \
             patch.object(n.subprocess, 'run', return_value=Mock(stdout=json.dumps(source_probe()).encode())), \
             patch.object(n.subprocess, 'Popen', return_value=child), patch.object(n.signal, 'signal'):
            self.assertEqual(n.run_worker(settings), 0)
        self.assertEqual(events, ['EOF', 'wait'])

    def test_unknown_transfer_closes_source_without_starting_encoder(self):
        response = Mock(); response.read.return_value = b'bytes'
        with patch.object(n, 'private_environment', return_value={}), \
             patch.object(n.security, 'open_source', return_value=response), \
             patch.object(n.subprocess, 'run', return_value=Mock(stdout=json.dumps(source_probe('unknown')).encode())), \
             patch.object(n.subprocess, 'Popen') as start, patch.object(n.signal, 'signal'):
            with self.assertRaises(ValueError):n.run_worker({'tuner': 'tuner', 'tools': '/tools', 'command': ['ffmpeg', '-i', 'http://tuner'], 'directory': str(self.root)})
        start.assert_not_called(); response.close.assert_called_once()

    def test_group_signal_does_not_interrupt_encoder_twice(self):
        handlers = {}
        response = Mock()
        response.read.return_value = b'fixture TS'
        response.read1.side_effect = lambda size: handlers[n.signal.SIGINT](n.signal.SIGINT, None)
        child = Mock()
        child.poll.return_value = None
        child.wait.return_value = 0
        child.stdin.closed = False
        child.stdin.write.side_effect = lambda data: len(data)
        with patch.object(n, 'private_environment', return_value={}), \
                patch.object(n.security, 'open_source', return_value=response), \
                patch.object(n.subprocess, 'run', return_value=Mock(stdout=json.dumps(source_probe()).encode())), \
                patch.object(n.subprocess, 'Popen', return_value=child), \
                patch.object(n.signal, 'signal', side_effect=lambda sig, handler: handlers.update({sig: handler})):
            self.assertEqual(n.run_worker({'tuner': 'tuner', 'tools': '/tools', 'command': ['ffmpeg', '-i', 'http://tuner'], 'directory': str(self.root)}), 0)
        child.send_signal.assert_not_called()
        child.stdin.close.assert_called_once()
        response.close.assert_called_once()

    def test_pes_fragmentation_stuffing_and_deduplication(self):
        xml = b'<tt xmlns="http://www.w3.org/ns/ttml"><body><p begin="00:00:10.000" end="00:00:11.000"><span>Hello &amp; goodbye</span><br/>Next line</p></body></tt>'
        data = transport(xml)
        p = n.CaptionInput(0x39, 10)
        for byte in data:p.feed(bytes([byte]))
        p.feed(transport(xml, counter=len(data)//188 % 16))
        self.assertEqual(p.documents, 2); self.assertEqual(p.errors, 0)
        self.assertEqual(p.cues, {(0, 1, 'Hello & goodbye\nNext line')})

    def test_missing_transport_packet_does_not_emit_partial_xml(self):
        xml = b'<tt xmlns="http://www.w3.org/ns/ttml"><body><p begin="00:00:10.000" end="00:00:11.000">'+b'x'*500+b'</p></body></tt>'
        data = transport(xml)
        p = n.CaptionInput(0x39, 10)
        p.feed(data[:188]+data[376:])
        self.assertFalse(p.cues); self.assertGreater(p.errors, 0)
        p.feed(transport(xml, counter=8))
        self.assertEqual(p.documents, 1)

    def test_unsafe_xml_is_not_caption_content(self):
        p = n.CaptionInput(0x39, 0)
        p.feed(transport(b'<!DOCTYPE tt><tt/>'))
        self.assertFalse(p.cues); self.assertEqual(p.errors, 1)

    def test_caption_pts_wrap_during_a_long_running_capture(self):
        xml = b'<tt xmlns="http://www.w3.org/ns/ttml"><body><p begin="26:30:44.218" end="26:30:45.218">After wrap</p></body></tt>'
        p = n.CaptionInput(0x39, n.PTS_WRAP-.5)
        p.feed(transport(xml, stamp=45000))
        cue = next(iter(p.cues))
        self.assertAlmostEqual(cue[0], 1.000311, places=3)

    def test_subtitles_match_segments_have_timestamp_map_and_remain_after_detach(self):
        for index in range(2):(self.root/f'seg_{index}.ts').write_bytes(b'transport fixture')
        p = n.CaptionInput(0x39, 0); p.cues = {(3, 5, 'Hello <viewer>')}
        output = n.CaptionOutput(self.root, p, Path('/tools'), {})
        (self.root/'index.m3u8').write_text('#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:0\n#EXTINF:4,\nseg_0.ts\n#EXTINF:4,\nseg_1.ts\n')
        with patch.object(n.subprocess, 'run', return_value=Mock(stdout=b'{"packets":[{"pts_time":"1.400000"}]}')):
            output.publish()
        first = (self.root/'captions/seg_0.vtt').read_text()
        second = (self.root/'captions/seg_1.vtt').read_text()
        self.assertIn('MPEGTS:127920', first)
        self.assertIn('00:00:03.000 --> 00:00:04.000', first)
        self.assertIn('00:00:04.000 --> 00:00:05.000', second)
        self.assertIn('Hello &lt;viewer&gt;', first)
        p.cues.clear();output.publish()
        self.assertEqual((self.root/'captions/seg_0.vtt').read_text(), first)
        (self.root/'seg_0.ts').unlink()
        (self.root/'index.m3u8').write_text('#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:1\n#EXTINF:4,\nseg_1.ts\n#EXT-X-ENDLIST\n')
        output.publish(force=True)
        self.assertFalse((self.root/'captions/seg_0.vtt').exists())
        self.assertIn('#EXT-X-ENDLIST', (self.root/'captions/index.m3u8').read_text())

    def test_packet_delivery_does_not_rescan_unchanged_playlists(self):
        p=n.CaptionInput(0x39,0);output=n.CaptionOutput(self.root,p,Path('/tools'),{})
        (self.root/'seg_0.ts').write_bytes(b'fixture')
        playlist=self.root/'index.m3u8';playlist.write_text('#EXTM3U\n#EXTINF:4,\nseg_0.ts\n')
        with patch.object(n.time,'monotonic',side_effect=[1,2,3]), \
             patch.object(n,'media_entries',wraps=n.media_entries) as reading, \
             patch.object(n.subprocess,'run',return_value=Mock(stdout=b'{"packets":[{"pts_time":"1.4"}]}')):
            output.publish();output.publish()
            self.assertEqual(reading.call_count,1)
            playlist.write_text(playlist.read_text()+'#EXT-X-ENDLIST\n')
            output.publish();self.assertEqual(reading.call_count,2)

    def test_resume_preserves_existing_captions_and_marks_a_missing_prefix(self):
        (self.root/'index.m3u8').write_text('#EXTM3U\n#EXTINF:4,\nseg_00000.ts\n#EXTINF:4,\nseg_00001.ts\n')
        capdir=self.root/'captions';capdir.mkdir();original=b'WEBVTT\n\nold verified text\n'
        (capdir/'seg_00000.vtt').write_bytes(original)
        output=n.CaptionOutput(self.root,n.CaptionInput(0x39,0),Path('/tools'),{})
        self.assertEqual((capdir/'seg_00000.vtt').read_bytes(),original)
        self.assertEqual((capdir/'seg_00001.vtt').read_text(),'WEBVTT\n\n')
        self.assertEqual(json.loads((self.root/'caption-recovery.json').read_text())['missing'],['seg_00001.ts'])


class NextGenServerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=ROOT/'tools/test/.work'); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        sp = importlib.util.spec_from_file_location('nextgen_server', ROOT/'server/server.py')
        self.s = importlib.util.module_from_spec(sp)
        with patch.dict(os.environ, ROOFTOPTV_CONFIG=str(self.root/'config.json')):sp.loader.exec_module(self.s)
        self.s._cc_flag = []

    def test_default_off_and_atsc1_command_is_unchanged(self):
        self.assertEqual(self.s.cfg['nextgen_tools_dir'], '')
        legacy = self.s.build_ffmpeg('http://tuner/auto/v17.1', '/output')
        self.assertNotIn(n.FORMAT_MARKER, ' '.join(legacy))
        wrapped = self.s.nextgen_capture_command(legacy, 'http://tuner/auto/v17.1', '/output', True)
        self.assertTrue(wrapped[1].endswith('capture.py'))
        self.assertEqual(json.loads(wrapped[-1])['command'], legacy)
        self.s.nextgen_source_urls.add('http://tuner/auto/v117.1')
        with self.assertRaises(ValueError):self.s.nextgen_capture_command([], 'http://tuner/auto/v117.1', '/output', True)

    def test_hardware_decode_preference_does_not_bypass_source_color_selection(self):
        self.s.cfg.update(hw_decode=True, nextgen_tools_dir='/private')
        self.s.nextgen_source_urls.add('http://tuner/auto/v105.1')
        self.assertFalse(self.s.capture_policy(nextgen=True)['decode'])
        self.assertEqual(self.s.capture_policy(nextgen=True)['nextgen_tools'],'/private')
        self.assertTrue(self.s.capture_policy()['decode'])
        for profile in ('live', 'rec', 'mv'):
            command = self.s.build_ffmpeg('http://tuner/auto/v105.1', '/output', profile=profile)
            self.assertIn(n.FORMAT_MARKER, command[command.index('-vf')+1])
            self.assertNotIn('-hwaccel', command)
            self.assertEqual(command[command.index('-ar')+1], '48000')
        command = self.s.build_adaptive_ffmpeg('http://tuner/auto/v105.1', '/output', True, 'live', False)
        self.assertIn(n.FORMAT_MARKER, command[command.index('-filter_complex')+1])
        self.assertIn('-ar', command)
        with patch.object(self.s, 'check_nextgen_tools'):
            wrapped = self.s.nextgen_capture_command(command, 'http://tuner/auto/v105.1', '/output', True)
        descriptor = json.loads(wrapped[-1])
        self.assertEqual(descriptor['command'], command)
        self.assertTrue(descriptor['captions'])
        self.assertEqual(descriptor['directory'], '/output')

    def test_metadata_flags_station_without_a_100_number(self):
        self.s.nextgen_source_urls.add('http://tuner/auto/v5.1')
        self.assertTrue(self.s.is_nextgen_source('http://tuner/auto/v5.1'))
        self.assertFalse(self.s.is_nextgen_source('http://tuner/auto/v17.1'))

    def test_codec_spellings_and_explicit_flags(self):
        for metadata in ({'VideoCodec': 'HEVC'}, {'VideoCodec': 'h265'},
                         {'VideoCodec': ' H.265 '}, {'AudioCodec': 'AC4'},
                         {'AudioCodec': 'ac-4'}, {'ATSC3': True}, {'ATSC3': 1},
                         {'ATSC3': 'true'}):
            with self.subTest(metadata=metadata):
                self.assertTrue(self.s.is_nextgen(dict(GuideNumber='5.1', **metadata)))

    def test_numbers_and_false_flags_do_not_identify_nextgen(self):
        for number in ('5.1', '105.1', '100', '501', '1001'):
            for flag in (None, False, 0, '0', 'false'):
                with self.subTest(number=number, flag=flag):
                    self.assertFalse(self.s.is_nextgen({'GuideNumber': number, 'ATSC3': flag,
                                                       'VideoCodec': 'MPEG2', 'AudioCodec': 'AC3'}))
            self.assertFalse(self.s.is_nextgen({'GuideNumber': number}))
            self.assertFalse(self.s.is_nextgen_source('http://tuner/auto/v'+number))

    def test_lineup_metadata_controls_visibility_and_playback_together(self):
        def entry(number, **metadata):
            return dict(GuideNumber=number, GuideName=number,
                        URL='http://tuner/auto/v'+number, **metadata)
        data = [entry('5.1', VideoCodec='H265'), entry('7.1', AudioCodec='AC-4'),
                entry('105.1', VideoCodec='MPEG2', AudioCodec='AC3'),
                entry('501'), entry('9.1', VideoCodec='H265', DRM=1)]
        def response(*args, **kwargs):
            return io.BytesIO(json.dumps(data).encode())
        with patch.object(self.s.urllib.request, 'urlopen', side_effect=response):
            self.assertEqual([c['guide'] for c in self.s.shown_lineup()], ['105.1', '501'])
            self.s.cfg['hide_nextgen'] = False
            lineup = self.s.shown_lineup()
            self.assertEqual([c['guide'] for c in lineup], ['5.1', '7.1', '105.1', '501'])
            for channel in lineup:
                self.assertEqual(self.s.is_nextgen_source(channel['url']), channel['nextgen'])
                command = self.s.build_ffmpeg(channel['url'], '/output')
                self.assertEqual(n.FORMAT_MARKER in ' '.join(command), channel['nextgen'])
            self.assertFalse(self.s.is_nextgen_source('http://tuner/auto/v9.1'))
            # A successful rescan replaces stale metadata, rather than retaining
            # a previously classified URL forever.
            data[0] = entry('5.1', VideoCodec='MPEG2', AudioCodec='AC3')
            self.s.get_lineup()
            self.assertFalse(self.s.is_nextgen_source(data[0]['URL']))

    def test_media_tool_capability_check_is_cached_and_invalidated_on_binary_change(self):
        for name in ('ffmpeg', 'ffprobe'):(self.root/name).write_bytes(b'fixture')
        with patch.object(self.s.media_security, 'trusted_tools'), patch.object(self.s.subprocess, 'run', return_value=Mock(returncode=0)) as run:
            self.s.check_nextgen_tools(str(self.root));self.s.check_nextgen_tools(str(self.root))
            self.assertEqual(run.call_count, 1)
            (self.root/'ffmpeg').write_bytes(b'changed fixture')
            self.s.check_nextgen_tools(str(self.root))
            self.assertEqual(run.call_count, 2)

    def test_single_quality_caption_reply_uses_existing_timeline(self):
        (self.root/'nextgen-source.json').write_text('{"adaptive": false}')
        (self.root/'master-mv.m3u8').write_text('#EXTM3U\n')
        reply = self.s.quality_reply({'playlist': '/hls/fixture/index.m3u8', 'lease_id': 'same'},
                                     str(self.root), '/hls/fixture', True, True)
        self.assertEqual(reply['multiview_playlist'], reply['full_playlist'])
        self.assertEqual(reply['lease_id'], 'same')

    def test_independent_missing_captions_are_not_silently_reported_as_recovered(self):
        (self.root/'nextgen-source.json').write_text('{"captions_pid":57}')
        (self.root/'index.m3u8').write_text('#EXTM3U\n#EXT-X-TARGETDURATION:4\n#EXTINF:4,\nseg_00000.ts\n#EXT-X-ENDLIST\n')
        message=self.s.finalize_nextgen_captions(str(self.root))
        self.assertIn('captions were lost',message)
        self.assertEqual((self.root/'captions/seg_00000.vtt').read_bytes(),b'WEBVTT\n\n')
        self.assertIn('#EXT-X-ENDLIST',(self.root/'captions/index.m3u8').read_text())
        self.assertIn('captions were lost',self.s.finalize_nextgen_captions(str(self.root)))

    def test_caption_manifest_has_full_only_recording_url_and_measured_subtitle_bytes(self):
        (self.root/'index.m3u8').write_text('#EXTM3U\n#EXTINF:4,\nseg_0.ts\n')
        (self.root/'seg_0.ts').write_bytes(b'x'*4000)
        (self.root/'enc-master.m3u8').write_text('#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=9999,RESOLUTION=1920x1080,CODECS="avc1.64002a,mp4a.40.2"\nindex.m3u8\n')
        (self.root/'nextgen-source.json').write_text('{"captions_pid":57,"captions_language":"eng","adaptive":false}')
        self.assertFalse(self.s.publish_quality_manifest(str(self.root)))
        (self.root/'captions').mkdir()
        (self.root/'captions/index.m3u8').write_text('#EXTM3U\n#EXTINF:4,\nseg_0.vtt\n')
        (self.root/'captions/seg_0.vtt').write_bytes(b'x'*100)
        with patch.object(self.s, 'quality_frame_rate', return_value=59.94):
            self.assertTrue(self.s.publish_quality_manifest(str(self.root)))
        master = (self.root/'captions-master.m3u8').read_text()
        self.assertIn('BANDWIDTH=8200', master)
        self.assertIn('SUBTITLES="nextgen"', master)
        self.assertIn('URI="captions/index.m3u8"', master)
        self.assertIn('NAME="English"', master)
        self.assertEqual(master.count('#EXT-X-STREAM-INF'), 1)
        for name in ('single.m3u8', 'single-mv.m3u8'):
            fixed=(self.root/name).read_text()
            self.assertIn('SUBTITLES="nextgen"',fixed)
            self.assertIn('URI="captions/index.m3u8"',fixed)
            self.assertEqual(fixed.count('#EXT-X-STREAM-INF'),1)
            self.assertNotIn('FRAME-RATE=',fixed)


    def test_supervisor_exit_does_not_release_capacity_while_its_encoder_is_alive(self):
        proc=Mock(pid=2121);proc.poll.return_value=0;proc.wait.return_value=0
        proc._rooftoptv_supervised_group=True
        with patch.object(self.s,'supervised_group_alive',return_value=True):
            self.assertFalse(self.s.process_exited(proc))
        with patch.object(self.s,'supervised_group_alive',return_value=False):
            self.assertTrue(self.s.process_exited(proc))

    def test_group_observation_requires_no_live_owned_members(self):
        pid=self.root/'421';pid.mkdir();stat=pid/'stat'
        stat.write_text('421 (encoder with ) paren) S 99 2121 2121 0 0\n')
        self.assertTrue(self.s.supervised_group_alive(2121,str(self.root)))
        stat.write_text('421 (encoder) Z 99 2121 2121 0 0\n')
        self.assertFalse(self.s.supervised_group_alive(2121,str(self.root)))
        stat.write_text('421 (other) S 99 999 999 0 0\n')
        self.assertFalse(self.s.supervised_group_alive(2121,str(self.root)))
        stat.write_text('unreadable identity')
        self.assertTrue(self.s.supervised_group_alive(2121,str(self.root)))

    @unittest.skipUnless(sys.platform.startswith('linux'),'Linux process-group retirement')
    def test_real_encoder_group_outlives_its_supervisor_without_releasing_owner(self):
        ready,done=self.root/'ready',self.root/'done'
        child=('import pathlib,time; ready=pathlib.Path(%r); done=pathlib.Path(%r); '
               'ready.write_text("ready"); deadline=time.monotonic()+5\n'
               'while not done.exists() and time.monotonic()<deadline: time.sleep(.01)') % (str(ready),str(done))
        parent=('import subprocess,sys,pathlib,time; subprocess.Popen([sys.executable,"-c",%r]); '
                'ready=pathlib.Path(%r); deadline=time.monotonic()+3\n'
                'while not ready.exists() and time.monotonic()<deadline: time.sleep(.01)') % (child,str(ready))
        # Keep all writable descriptors inside the guarded regression tree.
        with (self.root/'group-process.log').open('w+b') as process_log:
            proc=subprocess.Popen([sys.executable,'-c',parent],stdin=process_log,
                                  stdout=process_log,stderr=process_log,start_new_session=True)
        proc._rooftoptv_supervised_group=True
        try:
            self.assertEqual(proc.wait(timeout=4),0)
            self.assertTrue(ready.exists())
            self.assertFalse(self.s.process_exited(proc))
            done.write_text('stop')
            deadline=time.monotonic()+3
            while not self.s.process_exited(proc) and time.monotonic()<deadline:time.sleep(.02)
            self.assertTrue(self.s.process_exited(proc))
        finally:
            done.write_text('stop')


if __name__ == '__main__':unittest.main()
