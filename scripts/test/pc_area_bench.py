import sys,json,time,ctypes as C
from pathlib import Path
import numpy as np,cv2
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'scripts'))
from pc_dxgi import Capture,method,Mapped,check
capture=Capture(size=416,crop_size=932)
try:
 update=method(capture.context,48,None,C.c_void_p,C.c_uint,C.c_void_p,C.c_void_p,C.c_uint,C.c_uint)
 rng=np.random.default_rng(123);results=[]
 for name,image in [('zero',np.zeros((932,932,4),np.uint8)),('white',np.full((932,932,4),255,np.uint8)),('noise',rng.integers(0,256,(932,932,4),dtype=np.uint8)),('grid',np.repeat(((np.indices((932,932)).sum(axis=0)%2)*255).astype(np.uint8)[:,:,None],4,axis=2))]:
  image[:,:,3]=255;update(capture.context,capture.resize.input,0,None,C.c_void_p(image.ctypes.data),932*4,0)
  output=capture.resize.run();capture.copy(capture.context,capture.staging,0,0,0,0,output,0,None)
  mapped=Mapped();check(capture.map(capture.context,capture.staging,0,1,0,C.byref(mapped)))
  try:
   memory=(C.c_ubyte*(mapped.row_pitch*416)).from_address(mapped.data)
   rgba=np.ndarray((416,416,4),np.uint8,buffer=memory,strides=(mapped.row_pitch,4,1))
   actual=cv2.cvtColor(rgba,cv2.COLOR_RGBA2BGR)
  finally:capture.unmap(capture.context,capture.staging,0)
  expected=cv2.resize(image[:,:,:3],(416,416),interpolation=cv2.INTER_AREA)
  delta=np.abs(actual.astype(np.int16)-expected.astype(np.int16));results.append({'pattern':name,'max_byte_error':int(delta.max()),'mean_byte_error':float(delta.mean())})
  assert delta.max()<=1,results[-1]
 durations=[]
 for i in range(110):
  started=time.perf_counter();output=capture.resize.run();capture.copy(capture.context,capture.staging,0,0,0,0,output,0,None)
  mapped=Mapped();check(capture.map(capture.context,capture.staging,0,1,0,C.byref(mapped)));capture.unmap(capture.context,capture.staging,0)
  if i>=10:durations.append((time.perf_counter()-started)*1000)
 report={'patterns':results,'gpu_area_and_readback_ms_p50':float(np.median(durations)),'gpu_area_and_readback_ms_p95':float(np.percentile(durations,95))}
 (Path(__file__).resolve().parents[2]/'build/pc416/gpu-area.json').write_text(json.dumps(report,indent=2));print(json.dumps(report))
finally:capture.close()
