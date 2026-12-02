"""Task #76: include 4K in the observed 62.5 metadata correction, without lowering quality."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from app.bili import Client,stream_fps


class Bili4kFpsTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.client=Client(Path(self.temp.name)/'cookies.txt')

    def select(self,*videos,codec='auto'):
        self.client.playurl=Mock(return_value={'accept_quality':sorted({v['id'] for v in videos}),
            'dash':{'video':list(videos),'audio':[{'id':30280,'codecs':'mp4a.40.2'}]}})
        return self.client.best_streams('BVtest',1,codec=codec)

    def video(self,**changes):
        return {'id':120,'width':3840,'height':2160,'frameRate':'62.500','codecs':'avc1',**changes}

    def test_observed_625_is_corrected_for_all_three_tiers(self):
        for qn in (74,116,120):
            for raw in ('62.500','62.5','125/2'):
                with self.subTest(qn=qn,raw=raw):
                    self.assertEqual(stream_fps(self.video(id=qn,frameRate=raw)),60)

    def test_real_5994_30_and_120_rates_are_unchanged(self):
        for qn in (74,116,120):
            for raw,expected in (('60000/1001',59.94),('59.94',59.94),('30',30),('60',60),('120',120)):
                with self.subTest(qn=qn,raw=raw):
                    self.assertEqual(stream_fps(self.video(id=qn,frameRate=raw)),expected)

    def test_unconfirmed_tiers_keep_625(self):
        for qn in (6,16,32,64,80,112,125,126,127,None):
            with self.subTest(qn=qn):
                self.assertEqual(stream_fps(self.video(id=qn)),62.5)

    def test_snake_case_field_is_also_corrected(self):
        video=self.video();video.pop('frameRate');video['frame_rate']='62.500'
        _,_,info=self.select(video)
        self.assertEqual(info['fps'],60)
        self.assertEqual(info['source_fps_raw'],'62.500')

    def test_4k_selection_keeps_raw_metadata_and_dimensions(self):
        video=self.video();original=dict(video)
        selected,_,info=self.select(video)
        self.assertEqual(selected,original)
        self.assertEqual(info['qn'],120)
        self.assertEqual((info['width'],info['height']),(3840,2160))
        self.assertEqual(info['fps'],60)
        self.assertEqual(info['source_fps_raw'],'62.500')
        self.assertFalse(info['limited'])

    def test_625_does_not_override_equivalent_codec_preference(self):
        avc=self.video(frameRate='60')
        hevc=self.video(codecs='hev1')
        self.assertEqual(self.select(hevc,avc)[0]['codecs'],'avc1')
        self.assertEqual(self.select(hevc,avc,codec='hev')[0]['codecs'],'hev1')

    def test_real_120_fps_keeps_priority(self):
        video=self.video(frameRate='120',codecs='hev1')
        selected,_,info=self.select(self.video(),video,codec='avc')
        self.assertEqual(selected,video)
        self.assertEqual(info['fps'],120)
        self.assertEqual(info['source_fps_raw'],'120')

    def test_4k_keeps_priority_over_lower_resolution(self):
        lower=self.video(id=116,width=1920,height=1080,frameRate='120')
        selected,_,info=self.select(lower,self.video())
        self.assertEqual(selected['id'],120)
        self.assertEqual((info['width'],info['height'],info['fps']),(3840,2160,60))
