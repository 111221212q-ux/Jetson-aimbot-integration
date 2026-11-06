"""Pixel-exact640/416 coding after capture/resize; reversible predictor then zstd."""
import ctypes
import struct
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import numpy as np
import zstandard as zstd
from pc_protocol import RAW,ZSTD_FILTER,ZSTD_FILTER4,RAW_SIZE
try:
    from isal.isal_zlib import crc32 as frame_crc32
except ImportError:
    from zlib import crc32 as frame_crc32

_native=None
try:
    _native=ctypes.CDLL(str(Path(__file__).resolve().parents[1]/'build/pc-input/pc_filter.dll'))
    _native.encode.argtypes=[ctypes.c_char_p,ctypes.c_void_p]
    if hasattr(_native,"encode_size"):_native.encode_size.argtypes=[ctypes.c_char_p,ctypes.c_void_p,ctypes.c_int]
except OSError:pass

def filter_bytes(raw,size=640):
    if size not in (416,640) or len(raw)!=size*size*3:raise ValueError('Expected negotiated square BGR')
    count=len(raw)
    if _native and (size==640 or hasattr(_native,'encode_size')):
        out=bytearray(count);buffer=(ctypes.c_uint8*count).from_buffer(out)
        if hasattr(_native,'encode_size'):_native.encode_size(raw,buffer,size)
        else:_native.encode(raw,buffer)
        return out
    image=np.frombuffer(raw,np.uint8).reshape(size,size,3)
    planar=image.transpose(0,2,1).copy()
    planar[:,0]=np.subtract(planar[:,0],planar[:,1],dtype=np.uint8)
    planar[:,2]=np.subtract(planar[:,2],planar[:,1],dtype=np.uint8)
    planar[:,:,1:]=np.subtract(planar[:,:,1:],planar[:,:,:-1],dtype=np.uint8)
    return planar.tobytes()

def unfilter_bytes(filtered,size=640):
    # Independent Python reference for native decoder parity tests.
    a=np.frombuffer(filtered,np.uint8).reshape(size,3,size)
    p=np.cumsum(a,axis=2,dtype=np.uint64).astype(np.uint8)
    p[:,0]+=p[:,1];p[:,2]+=p[:,1]
    return p.transpose(0,2,1).copy().tobytes()

class Encoder:
    def __init__(self,level=1,size=640):
        if size not in (416,640):raise ValueError("Unsupported encoder size")
        self.size=size
        self.pool=ThreadPoolExecutor(max_workers=4,thread_name_prefix='lossless')
        self.compressors=[zstd.ZstdCompressor(level=level,write_content_size=True) for _ in range(4)]
    def encode(self,raw):
        filtered=filter_bytes(raw,self.size);size=len(raw)//4
        pending=[self.pool.submit(self.compressors[i].compress,memoryview(filtered)[i*size:(i+1)*size]) for i in range(4)]
        blocks=[f.result() for f in pending]
        compressed=struct.pack('!4I',*(len(b) for b in blocks))+b''.join(blocks)
        return (RAW,raw) if len(compressed)>=len(raw) else (ZSTD_FILTER4,compressed)
    def close(self):self.pool.shutdown(wait=True)
