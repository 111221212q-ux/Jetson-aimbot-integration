import ctypes as C
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from pc_dxgi import Capture, D3D11_MAP_FLAG_DO_NOT_WAIT, DXGI_ERROR_WAS_STILL_DRAWING


class ReadbackTests(unittest.TestCase):
    def setUp(self):
        self.capture=Capture.__new__(Capture)
        self.capture.context=None
        self.capture.size=1
        self.capture.resize=None
        self.capture._last_read_us=0
        self.capture._poll_timer=None
        self.capture._free_staging=[]
        self.capture._pending=[(1,100),(2,200),(3,300)]
        self.ready=set()
        self.unmapped=[]
        self.pixel=(C.c_ubyte*4)(7,8,9,255)

        def map_slot(context,slot,index,access,flags,destination):
            self.assertEqual(flags,D3D11_MAP_FLAG_DO_NOT_WAIT)
            if slot not in self.ready:
                return C.c_long(DXGI_ERROR_WAS_STILL_DRAWING).value
            destination._obj.data=C.addressof(self.pixel)
            destination._obj.row_pitch=4
            return 0

        self.capture.map=map_slot
        self.capture.unmap=lambda context,slot,index:self.unmapped.append(slot)

    def test_selects_newest_ready_and_keeps_busy_slots_reserved(self):
        self.ready.update((1,3))
        raw,present,_=self.capture._read_latest()
        self.assertEqual((raw,present),(bytes((7,8,9)),300))
        self.assertEqual(self.unmapped,[3,1])
        self.assertEqual(self.capture._pending,[(2,200)])
        self.assertCountEqual(self.capture._free_staging,[1,3])
        self.ready.add(2)
        self.assertIsNone(self.capture._read_latest())
        self.assertCountEqual(self.capture._free_staging,[1,2,3])

    def test_pending_copy_shortens_acquire_wait(self):
        self.capture._queue_next=Mock()
        self.assertIsNone(self.capture.next())
        self.capture._queue_next.assert_called_once_with(1)
        self.capture._pending.clear()
        self.capture.next()
        self.capture._queue_next.assert_called_with(20)

    def test_full_buffer_releases_desktop_frame_without_reusing_slot(self):
        self.capture.duplicate=None
        def acquire(device,timeout,info,resource):
            info._obj.present=400
            info._obj.accumulated=1
            return 0
        self.capture.acquire=acquire
        self.capture.copy=Mock()
        self.capture.release_frame=Mock(return_value=0)
        self.capture._queue_next(1)
        self.capture.copy.assert_not_called()
        self.capture.release_frame.assert_called_once_with(None)
        self.assertEqual(self.capture._pending,[(1,100),(2,200),(3,300)])


if __name__=='__main__':
    unittest.main()
