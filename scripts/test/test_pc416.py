from copy import deepcopy
from pathlib import Path
import json,sys,tempfile,threading,unittest,importlib.util
from types import SimpleNamespace
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'scripts'));sys.path.insert(0,str(ROOT/'webui'))
from pc_geometry import geometry
from pc_protocol import Header,FRAME
import models
from nano_backend import Console

class GeometryTests(unittest.TestCase):
    def test_explicit_mode_pairs_and_protocol_versions(self):
        self.assertEqual(geometry(),(640,640,1));self.assertEqual(geometry(416,932),(416,932,2))
        self.assertEqual(geometry(416,416),(416,416,2))
        self.assertEqual(geometry(640,1280),(640,1280,2))
        for values in ((416,640),(412,932),(640,932),(True,640),(-1,932)):
            with self.assertRaises(ValueError):geometry(*values)
        h=Header(FRAME,version=2,width=416,height=416,aux1=932)
        self.assertEqual(Header.unpack(h.pack()),h)
        with self.assertRaises(ValueError):Header.unpack(Header(FRAME,version=3).pack())

    def test_profile_launch_requires_matching_model_and_crop(self):
        p=models.load_profile('delta-force-yolo26-640');p=deepcopy(p)
        p['capture']['source']='pc';p['capture'].setdefault('pc',{}).update(input_size=416,crop_size=932,game='delta-force')
        p['contract']['input']['shape']=[1,3,416,416]
        args=SimpleNamespace(profile='delta-force',mode='sim',video=None,max_frames=1,preview=False,passthrough=True,telemetry=None,collect=None,mouse=None)
        command=models.launch_command(models.validate_profile(p),args)
        self.assertEqual(command[command.index('--capture-size')+1],'416x416')
        self.assertEqual(command[command.index('--pc-crop-size')+1],'932')
        p['capture']['pc']['crop_size']=416
        command=models.launch_command(models.validate_profile(p),args)
        self.assertEqual(command[command.index('--pc-crop-size')+1],'416')
        p['capture']['source']='camera'
        with self.assertRaises(ValueError):models.validate_profile(p)
        p['capture']['source']='pc'
        p['contract']['input']['shape']=[1,3,640,640]
        with self.assertRaises(ValueError):models.validate_profile(p)

    def test_variant_switch_is_geometry_atomic_and_preserves_preferences(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'profiles').mkdir()
            p=models.load_profile('delta-force-yolo26-640');p=deepcopy(p);p['capture']['source']='pc'
            p['capture'].setdefault('pc',{})['game']='delta-force'
            target=deepcopy(p);target['contract']['input']['shape']=[1,3,416,416]
            target['engine']='engine/example-416.engine';target['capture']['pc'].update(input_size=416,crop_size=932)
            for name,value in [('delta-force',p),('delta-force-yolo26-640',p),('delta-force-yolo26-416',target)]:
                (root/'profiles'/f'{name}.json').write_text(json.dumps(value),encoding='utf-8')
            console=Console(root)
            new=console.save('delta-force',{'model_variant':'delta-force-yolo26-416'})
            self.assertEqual(new['capture']['pc']['crop_size'],932)
            self.assertEqual(new['contract']['input']['shape'],[1,3,416,416])
            new=console.save('delta-force',{'capture':{'pc':{'crop_size':416}}})
            self.assertEqual(new['capture']['pc']['crop_size'],416)
            new=console.save('delta-force',{'model_variant':'delta-force-yolo26-416'})
            self.assertEqual(new['capture']['pc']['crop_size'],416)
            for key in ('targets','control','ads_speed','delay_ms','auto_fire'):
                self.assertEqual(new.get(key),p.get(key))
            new=console.save('delta-force',{'model_variant':'delta-force-yolo26-640'})
            self.assertEqual(new['capture']['pc']['crop_size'],640)
            self.assertEqual(new['contract']['input']['shape'],[1,3,640,640])
            with self.assertRaises(ValueError):console.save('delta-force',{'model_variant':'delta-force-yolo26-416','capture':{'source':'camera'}})
            self.assertEqual(console.profile('delta-force'),new)
            new=console.save('delta-force',{'capture':{'pc':{'crop_size':1280}}})
            self.assertEqual(geometry(640,new['capture']['pc']['crop_size']),(640,1280,2))
            new=console.save('delta-force',{'model_variant':'delta-force-yolo26-640'})
            self.assertEqual(new['capture']['pc']['crop_size'],1280)
            new=console.save('delta-force',{'model_variant':'delta-force-yolo26-416'})
            self.assertEqual(new['capture']['pc']['crop_size'],932)
            new=console.save('delta-force',{'model_variant':'delta-force-yolo26-640','capture':{'pc':{'crop_size':1280}}})
            self.assertEqual(new['capture']['pc']['crop_size'],1280)
            new=console.save('delta-force',{'capture':{'source':'camera'}})
            self.assertEqual(new['capture']['pc']['crop_size'],640)

    @unittest.skipUnless(importlib.util.find_spec('zstandard'),'Optional Windows sender Python codec; Nano native decoder is tested separately')
    def test_416_codec_roundtrip(self):
        import numpy as np,zstandard as zstd,struct,pc_codec
        rng=np.random.default_rng(321)
        for raw in (bytes(416*416*3),rng.integers(0,256,416*416*3,dtype=np.uint8).tobytes()):
            filtered=pc_codec.filter_bytes(raw,416)
            self.assertEqual(pc_codec.unfilter_bytes(filtered,416),raw)
            encoder=pc_codec.Encoder(size=416)
            try:kind,payload=encoder.encode(raw)
            finally:encoder.close()
            if kind==pc_codec.RAW:self.assertEqual(payload,raw)
            else:
                lengths=struct.unpack('!4I',payload[:16]);offset=16;blocks=[]
                for size in lengths:
                    blocks.append(zstd.ZstdDecompressor().decompress(payload[offset:offset+size]));offset+=size
                self.assertEqual(offset,len(payload));self.assertEqual(pc_codec.unfilter_bytes(b''.join(blocks),416),raw)

    @unittest.skipUnless(sys.platform=='win32','Windows source generation')
    def test_same_game_mode_change_invalidates_old_encoded_slot(self):
        from pc_capture import LatestCapture,LatestEncoder,Image,EncodedImage
        source=LatestCapture.__new__(LatestCapture);source.condition=threading.Condition()
        source._settings=('delta-force',640,640);source.generation=0
        old=EncodedImage(1,100,b'','delta-force',0,b'',0,0)
        source.latest=old;encoder=LatestEncoder.__new__(LatestEncoder);encoder.source=source;encoder._latest=old
        self.assertIs(encoder.latest,old)
        source.configure('delta-force',416,932)
        self.assertIsNone(source.latest);self.assertIsNone(encoder.latest)
        source.latest=Image(2,200,b'','delta-force',size=416,crop_size=932,generation=1)
        self.assertIsNone(encoder.latest)
        source.configure('delta-force',416,932);self.assertEqual(source.generation,1)
        source.configure('delta-force',416,416)
        self.assertIsNone(source.latest);self.assertIsNone(encoder.latest)
        source.configure('delta-force',640,640)
        source.configure('delta-force',640,1280)
        self.assertEqual(source.generation,4)
        source.configure('delta-force',640,640,(1920,1080))
        self.assertEqual(source.desktop,(1920,1080))
        self.assertEqual(source.generation,5)

    @unittest.skipUnless(sys.platform=='win32','Windows sender config and BGRA packing')
    def test_resolve_nano_config_and_bgra_packing_parity(self):
        import numpy as np,pc_dxgi
        from pc_capture import resolve_nano_config
        state={'service':{'game':'apex','pc_game_code':3,'pc_geometry':[640,640],'pc_desktop':[1920,1080]},
               'games':[{'id':'apex','profile':{'capture':{'source':'pc','pc':{'input_size':640,'crop_size':640,'desktop_width':2560,'desktop_height':1440}}}}]}
        self.assertEqual(resolve_nano_config(state),('p3',640,640,(1920,1080)))
        self.assertEqual(resolve_nano_config(state,(3840,2160)),('p3',640,640,(3840,2160)))
        # A console that reports no code leaves the sender idle instead of
        # guessing a slot, and the same holds without a desktop geometry.
        state['service'].pop('pc_game_code')
        self.assertEqual(resolve_nano_config(state),(None,0,0,None))
        state['service']['pc_game_code']=3
        state['service'].pop('pc_desktop')
        self.assertEqual(resolve_nano_config(state),(None,0,0,None))
        rng=np.random.default_rng(77)
        buf=rng.integers(0,256,(17,17*4+12),dtype=np.uint8)
        view=np.ndarray((17,17,4),np.uint8,buffer=buf,strides=(buf.strides[0],4,1))
        for swap in (False,True):
            expected=np.ascontiguousarray(view[:,:,2::-1] if swap else view[:,:,:3]).tobytes()
            self.assertEqual(pc_dxgi.pack_bgr(buf.ctypes.data,buf.strides[0],17,swap),expected)
            old_dll,old_cv2=pc_dxgi._pack_dll,pc_dxgi.cv2
            try:
                pc_dxgi._pack_dll=None;pc_dxgi.cv2=None
                self.assertEqual(pc_dxgi.pack_bgr(buf.ctypes.data,buf.strides[0],17,swap),expected)
            finally:
                pc_dxgi._pack_dll,pc_dxgi.cv2=old_dll,old_cv2

    @unittest.skipUnless(sys.platform=='win32','Windows foreground geometry check')
    def test_foreground_excludes_desktop_shell(self):
        import types
        import pc_capture
        rect_obj=types.SimpleNamespace(left=0,top=0)
        class FakeUser32:
            def __init__(self,cls_name):self.cls_name=cls_name
            def GetForegroundWindow(self):return 123
            def GetClassNameW(self,hwnd,buf,size):buf.value=self.cls_name;return len(self.cls_name)
            def GetClientRect(self,hwnd,rect_ptr):
                r=rect_ptr._obj;r.left=0;r.top=0;r.right=2560;r.bottom=1440;return 1
            def ClientToScreen(self,hwnd,pt_ptr):
                p=pt_ptr._obj;p.x=0;p.y=0;return 1
        old=pc_capture.user32
        try:
            for cls in ('Progman','WorkerW'):
                pc_capture.user32=FakeUser32(cls)
                self.assertFalse(pc_capture.foreground(rect_obj,(2560,1440)))
            pc_capture.user32=FakeUser32('UnrealWindow')
            self.assertTrue(pc_capture.foreground(rect_obj,(2560,1440)))
        finally:
            pc_capture.user32=old

if __name__=='__main__':unittest.main()
