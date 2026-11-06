"""Explicit native receiver adversarial tests; requires a separate probe on18805."""
import argparse
from dataclasses import replace
import socket
import sys
import time
from pathlib import Path
import zlib
import zstandard as zstd
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from pc_protocol import *
from pc_geometry import geometry

clock=lambda:time.perf_counter_ns()//1000
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--host',default='192.168.55.1');parser.add_argument('--port',type=int,default=18805)
parser.add_argument('--size',type=int,default=640);parser.add_argument('--crop',type=int,default=640)
args=parser.parse_args()
_,_,version=geometry(args.size,args.crop)
RAW_SIZE=args.size*args.size*3
if args.port==18804:parser.error('Use a separate test receiver')
def connect(flags=257):
    s=socket.create_connection((args.host,args.port),2);s.settimeout(2);samples=[]
    for i in range(8):
        before=clock();s.sendall(Header(PING,sequence=i,send_us=before).pack());p=receive(s);after=clock()
        samples.append(((after-before)-(p.aux2-p.aux1),((p.aux1-before)+(p.aux2-after))//2))
    rtt,offset=min(samples);uncertainty=max(1,(rtt+1)//2)
    s.sendall(Header(HELLO,version=version,aux1=args.crop if version==2 else 0,width=args.size,height=args.size,desktop_width=2560,desktop_height=1440,
                     clock_offset_us=offset,uncertainty_us=uncertainty,flags=flags).pack())
    return s,offset,uncertainty
raw=bytes([i%251 for i in range(RAW_SIZE)])
packed=zstd.ZstdCompressor(level=1).compress(raw)
def frame(offset,uncertainty,**kw):
    now=clock()
    return replace(Header(FRAME,version=version,aux1=args.crop if version==2 else 0,payload_len=len(packed),raw_len=RAW_SIZE,sequence=1,capture_us=now,
        send_us=now,clock_offset_us=offset,width=args.size,height=args.size,desktop_width=2560,desktop_height=1440,
        crc=zlib.crc32(raw),codec=ZSTD,uncertainty_us=uncertainty),**kw)
def closed(s):
    try:receive(s)
    except (EOFError,ConnectionResetError,ConnectionAbortedError):return
    raise AssertionError('Malformed stream accepted')
passed=[]
for name,changes,payload in (
    ('geometry',{'width':641},packed),('version',{'version':3},packed),('oversize',{'payload_len':2**31},b''),
    ('crc',{'crc':1},packed),('codec',{'codec':999},packed),
    ('future',{'capture_us':clock()+60_000_000,'send_us':clock()+60_000_000},packed),
    ('clock_change',{'clock_offset_us':0},packed),('base',{'codec':ZSTD_XOR,'aux1':99},packed),
    ('decompression_shape',{},zstd.ZstdCompressor().compress(bytes(RAW_SIZE+1)))):
    s,off,unc=connect();assert receive(s).kind==ACK
    h=frame(off,unc,**changes)
    if name=='decompression_shape':h.payload_len=len(payload)
    s.sendall(h.pack()+payload);closed(s);s.close();passed.append(name)
for flags in (513,261):
    s,_,_=connect(flags);closed(s);s.close();passed.append('wrong_game_or_benchmark')
for i in range(3):
    s,off,unc=connect();assert receive(s).kind==ACK
    h=frame(off,unc,capture_us=clock()-100000)
    s.sendall(h.pack()+packed);a=receive(s);assert a.flags==DECODED
    h=frame(off,unc,sequence=2);s.sendall(h.pack()+packed);a=receive(s);assert a.flags==DECODED|PUBLISHED
    s.sendall(h.pack()+packed);closed(s);s.close();passed.append('stale_fresh_duplicate_reconnect')
s,off,unc=connect();assert receive(s).kind==ACK
s.sendall(frame(off,unc).pack()+packed[:5]);s.close();time.sleep(.1)
s,off,unc=connect();assert receive(s).kind==ACK
h=frame(off,unc);s.sendall(h.pack()+packed);assert receive(s).flags&DECODED
s.sendall(Header(STATUS).pack());s.close();passed.append('partial_disconnect_reconnect')
print({'passed':len(passed),'cases':passed})

# Exercise the actual Windows sender: one image followed by a quiet foreground
# scene keeps one session alive, sends no duplicate image and reports no fake FPS.
if sys.platform=='win32':
    import argparse,threading,tempfile
    from collections import deque
    import pc_capture
    from pc_codec import Encoder
    encoder=Encoder(size=args.size);codec,payload=encoder.encode(raw);encoder.close()
    item=pc_capture.EncodedImage(1,pc_capture.clock_us(),raw,'delta-force',codec,payload,0,zlib.crc32(raw),size=args.size,crop_size=args.crop)
    class Quiet:
        game='delta-force';reason='quiet foreground';frames=1;latest=item;generation=0;geometry=(args.size,args.crop)
        def next(self,after):
            if after==0:return self.latest
            time.sleep(.05);return None
    start=time.monotonic()
    with tempfile.TemporaryDirectory() as directory:
        options=argparse.Namespace(host=args.host,port=args.port,desktop=(2560,1440),bench_desktop=False,
            deadline=start+2.3,sync_interval=1,fps=120,telemetry=None,first_raw=None,status=Path(directory)/'status.json')
        counts={'sent':0,'bytes':0,'first_saved':False,'status_at':start,'started':start,'errors':[]}
        pc_capture.session(options,Quiet(),threading.Event(),deque(maxlen=240),counts,'delta-force')
        assert time.monotonic()-start>=2.3 and counts['sent']==1
    print('Actual sender idle heartbeat: one frame, no reconnect, no duplicate FPS')
