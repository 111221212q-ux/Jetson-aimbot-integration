import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

@unittest.skipUnless(sys.platform=='win32','Windows capture module')
class Timing(unittest.TestCase):
    def test_slow_status_storage_cannot_build_a_network_thread_queue(self):
        import threading
        from concurrent.futures import ThreadPoolExecutor
        from types import SimpleNamespace
        from unittest.mock import patch
        from pc_capture import queue_status
        entered=threading.Event();release=threading.Event();seen=[]
        def slow(args,source,metrics,totals):
            entered.set();release.wait(2);seen.append((metrics,totals['sent']))
        executor=ThreadPoolExecutor(max_workers=1)
        args=SimpleNamespace(status_executor=executor);metrics=[{'sequence':1}];totals={'sent':1,'errors':[]}
        try:
            with patch('pc_capture.write_status',slow):
                queue_status(args,None,metrics,totals);self.assertTrue(entered.wait(1))
                first=args.status_future;metrics.append({'sequence':2});totals['sent']=2
                queue_status(args,None,metrics,totals)
                self.assertIs(args.status_future,first)
                release.set();first.result(timeout=2)
                self.assertEqual(seen,[(({'sequence':1},),1)])
        finally:release.set();executor.shutdown(wait=True)

    def test_existing_image_constructors_and_missing_timestamps(self):
        from pc_capture import Image,EncodedImage,preparation_timing
        self.assertEqual(Image(1,100,b'','delta-force').capture_done_us,0)
        item=EncodedImage(1,100,b'','delta-force',4,b'',3.7,0)
        self.assertEqual(preparation_timing(item,1000),{})
    def test_phase_sum_preserves_the_original_source_timestamp(self):
        from pc_capture import EncodedImage,preparation_timing
        item=EncodedImage(1,1000,b'','delta-force',4,b'',3.7,0,capture_done_us=5000,
             encode_start_us=6000,encode_done_us=9700,encoded_published_us=10000)
        phases=preparation_timing(item,13800)
        self.assertEqual(phases,{'source_to_raw_ms':4,'encoder_queue_ms':1,'compress_ms':3.7,
                                'crc_and_publish_ms':.3,'encoded_wait_ms':3.8})
        self.assertAlmostEqual(sum(phases.values()),12.8)
        self.assertEqual(item.capture_us,1000)
        self.assertEqual(preparation_timing(item,9000),{})

    def test_should_exit_for_camera_only_exits_in_capture_card_mode(self):
        from pc_capture import should_exit_for_camera
        # Active PC game must stay alive.
        self.assertFalse(should_exit_for_camera({
            'service':{'running':True,'game':'apex','pc_game_code':3},
            'games':[{'id':'apex','profile':{'capture':{'source':'pc'}}}],
        }))
        # Active camera game must exit.
        self.assertTrue(should_exit_for_camera({
            'service':{'running':True,'game':'apex','pc_game_code':None},
            'games':[{'id':'apex','profile':{'capture':{'source':'camera'}}}],
        }))
        # Brief restart gap while switching to PC must not exit.
        self.assertFalse(should_exit_for_camera({
            'service':{'running':False,'game':None,'pc_game_code':None},
            'games':[{'id':'apex','profile':{'capture':{'source':'pc'}}},
                     {'id':'cs2','profile':{'capture':{'source':'camera'}}}],
        }))
        # Stopped service when all profiles are camera must exit.
        self.assertTrue(should_exit_for_camera({
            'service':{'running':False,'game':None,'pc_game_code':None},
            'games':[{'id':'apex','profile':{'capture':{'source':'camera'}}},
                     {'id':'cs2','profile':{'capture':{'source':'camera'}}}],
        }))

if __name__=='__main__':unittest.main()
