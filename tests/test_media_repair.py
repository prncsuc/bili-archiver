"""Regressions for observed Bili FPS/silent-source and YouTube HLS mux failures."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from fractions import Fraction
from unittest.mock import Mock,patch

from app.bili import Client,BiliError
from app.events import Events
from app.worker import Worker,probe
from app.media_repair import normalize_hls,timestamp_plan,verify_timestamps
from app.yt_task import _finish_media


class StreamMetadataTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.c=Client(Path(self.temp.name)/'cookies.txt')

    def test_625_metadata_does_not_override_equivalent_encoding_preference(self):
        video={'id':116,'width':1920,'height':1080,'frameRate':'62.500','codecs':'hev1'}
        avc={**video,'frameRate':'60','codecs':'avc1'}
        self.c.playurl=Mock(return_value={'accept_quality':[116],'dash':{'video':[video,avc],
                                         'audio':[{'id':30280,'codecs':'mp4a.40.2'}]}})
        v,_,info=self.c.best_streams('BVtest',1)
        self.assertEqual(v['codecs'],'avc1')
        self.c.playurl.return_value['dash']['video']=[video]
        _,_,info=self.c.best_streams('BVtest',1)
        self.assertEqual(info['fps'],60)
        self.assertEqual(info['source_fps_raw'],'62.500')

    def test_audio_in_extra_tier_is_kept(self):
        low={'id':80,'width':1920,'height':1080,'frameRate':'30'}
        high={**low,'id':116,'frameRate':'60'};audio={'id':30280,'codecs':'mp4a.40.2'}
        self.c.playurl=Mock(side_effect=[{'accept_quality':[116,80],'dash':{'video':[low],'audio':None}},
                                        {'dash':{'video':[high],'audio':[audio]}}])
        _,a,info=self.c.best_streams('BVtest',1)
        self.assertEqual(a,audio);self.assertFalse(info['source_audio_absent'])

    def test_absence_needs_second_valid_response_not_missing_field(self):
        video={'id':116,'width':1920,'height':1080,'frameRate':'60'}
        self.c.playurl=Mock(return_value={'accept_quality':[116],'dash':{'video':[video],'audio':None}})
        _,audio,info=self.c.best_streams('BVtest',1)
        self.assertIsNone(audio);self.assertTrue(info['source_audio_absent'])
        self.assertEqual(self.c.playurl.call_count,2)
        self.c.playurl=Mock(side_effect=[{'dash':{'video':[video],'audio':None}}, {'dash':{'video':[video]}}])
        self.assertFalse(self.c.best_streams('BVtest',1)[2]['source_audio_absent'])


class TimestampTest(unittest.TestCase):
    def test_b_frame_hole_uses_missing_display_slot_not_decode_index(self):
        packets=[{'pts':1,'dts':0,'duration':1,'flags':'K'}, {'duration':1},
                 {'pts':2,'dts':2,'duration':1}, {'pts':3,'dts':3,'duration':1}]
        bsf,fixed=timestamp_plan(packets,Fraction(1,60))
        self.assertEqual(fixed[1]['pts'],4)
        self.assertEqual(fixed[1]['dts'],1)
        self.assertEqual(fixed[0],packets[0])
        self.assertIn('setts',bsf)

    def test_ambiguous_holes_are_rejected(self):
        packets=[{'pts':1,'dts':0,'duration':1,'flags':'K'}, {'duration':1}, {'duration':1}]
        with self.assertRaisesRegex(BiliError,'不能唯一确定'):
            timestamp_plan(packets,Fraction(1,60))

    def test_duplicate_timing_is_rejected_even_with_identical_packet_count(self):
        before=[{'pts':i,'dts':i} for i in range(3)]
        after=[{'pts':0,'dts':0},{'pts':0,'dts':1},{'pts':2,'dts':2}]
        with self.assertRaises(BiliError):verify_timestamps(before,Fraction(1,60),after,Fraction(1,60))


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg required')
class MediaRepairTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.parts=self.root/'.parts';self.parts.mkdir()
        self.worker=Worker(Mock(),Mock(),self.root,{},events=Events(None));self.worker.check=Mock()
        self.task=Mock()

    def video(self,fps='60',container='mp4'):
        path=self.parts/('source.'+container)
        subprocess.run(['ffmpeg','-y','-v','error','-f','lavfi','-i','color=c=green:s=128x72:r='+fps,
                        '-t','1','-c:v','libx264','-threads','1','-pix_fmt','yuv420p','-bf','2',str(path)],check=True)
        return path

    def audio(self):
        path=self.parts/'audio.m4a'
        subprocess.run(['ffmpeg','-y','-v','error','-f','lavfi','-i','sine=sample_rate=48000',
                        '-t','1','-c:a','aac','-threads','1',str(path)],check=True)
        return path

    def info(self):
        return {'qn':116,'qn_name':'1080P 60帧','max_qn_name':'1080P 60帧','width':128,'height':72,
                'codec':'avc1','fps':60,'source_fps_raw':'62.5','limited':False,'source_audio_absent':False,
                'output_title':'B站测试','output_id':'BV1Ss411o7Fb','output_page':2,'output_part':'第二集'}

    def test_source_60_and_5994_are_preserved_despite_raw_625(self):
        for qn in (116,120):
            for fps in ('60','60000/1001'):
                with self.subTest(qn=qn,fps=fps):
                    self.parts.mkdir(exist_ok=True)
                    info={**self.info(),'qn':qn}
                    result=self.worker.finish_media(self.task,self.root,True,False,info,{'codecs':'mp4a.40.2'},
                                 self.video(fps),self.audio(),self.parts,False)
                    self.assertAlmostEqual(result['fps'],60 if fps=='60' else 59.94,delta=.1)
                    self.assertAlmostEqual(result['source_fps'],result['fps'],delta=.1)
                    self.assertEqual(result['source_fps_raw'],'62.5')
                    self.assertTrue(result['has_audio'])
                    self.assertEqual(result['file'],'B站测试 - P002 第二集 [BV1Ss411o7Fb].mp4')

    def test_30fps_source_cannot_pass_60fps_tier(self):
        for qn in (116,120):
            with self.subTest(qn=qn):
                with self.assertRaisesRegex(BiliError,'原始视频帧率'):
                    self.worker.finish_media(self.task,self.root,True,False,{**self.info(),'qn':qn},
                                  {'codecs':'mp4a.40.2'},self.video('30'),self.audio(),self.parts,False)
                self.assertFalse((self.root/'B站测试 - P002 第二集 [BV1Ss411o7Fb].mp4').exists())
                self.assertTrue((self.parts/'source.mp4').is_file())

    def test_verified_silent_video_is_saved_without_fabricated_track(self):
        info={**self.info(),'source_audio_absent':True}
        result=self.worker.finish_media(self.task,self.root,True,True,info,None,self.video(),None,self.parts,False)
        self.assertFalse(result['has_audio']);self.assertEqual(result['audio_status'],'none')
        self.assertIn('源视频无音轨',result['note'])
        self.assertEqual([s['codec_type'] for s in probe(self.root/result['file'])['streams']],['video'])

    def test_unconfirmed_missing_audio_is_rejected(self):
        with self.assertRaisesRegex(BiliError,'未确认源视频无声'):
            self.worker.finish_media(self.task,self.root,True,True,self.info(),None,self.video(),None,self.parts,False)

    def test_ts_named_mp4_normalizes_then_full_pipeline_succeeds(self):
        vf=self.video(container='ts');renamed=vf.with_suffix('.mp4');vf.rename(renamed);af=self.audio()
        # MPEG-TS with missing PTS/DTS on one PES packet: keep payload intact.
        data=bytearray(renamed.read_bytes());seen=0
        for pos in range(0,len(data)-188,188):
            if data[pos]!=0x47 or not data[pos+1]&0x40:continue
            control=(data[pos+3]>>4)&3
            start=pos+4+(1+data[pos+4] if control==3 else 0)
            if data[start:start+3]==b'\x00\x00\x01' and data[start+3]==0xe0:
                seen+=1
                if seen==2:data[start+7]&=0x3f;break
        self.assertGreaterEqual(seen,2);renamed.write_bytes(data)
        output=_finish_media(self.worker,self.task,{'duration':1,'id':'fixture','title':'封装修复样本'},self.root,True,True,
             {'width':128,'height':72,'fps':60,'codec':'h264','label':'fixture60'},{},self.parts,renamed,af)
        streams=probe(self.root/output['file'])['streams']
        self.assertEqual({s['codec_type'] for s in streams},{'video','audio'})
        self.assertAlmostEqual(output['fps'],60,delta=.1)

    def test_normalization_rejects_dropped_packets(self):
        vf=self.video(container='ts')
        from app.media_repair import inspect_media
        original=inspect_media(vf,count=True)
        invalid=json.loads(json.dumps(original));invalid['streams'][0]['nb_read_packets']='1'
        with patch('app.media_repair.inspect_media',side_effect=[original,original,invalid]):
            with self.assertRaisesRegex(BiliError,'数据包数量改变'):
                normalize_hls(vf,self.parts,self.task.log,lambda:None)
        self.assertTrue(vf.is_file())
