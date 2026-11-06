"""Lossless dynamic-fixture transport to an explicit SIM/probe port, never HIDG."""
import argparse
import ctypes
import json
from pathlib import Path
import socket
import sys
import time
import zlib
import cv2
import numpy as np
import zstandard as zstd
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from pc_protocol import *
from pc_codec import Encoder
import pc_codec
clock=lambda:time.perf_counter_ns()//1000
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('image');parser.add_argument('--host',default='192.168.55.1')
parser.add_argument('--port',type=int,default=18805);parser.add_argument('--seconds',type=float,default=12)
parser.add_argument('--fps',type=int,default=120);parser.add_argument('--noise',action='store_true')
parser.add_argument('--filtered',action='store_true')
parser.add_argument('--send-buffer',type=int,default=0)
parser.add_argument('--encoder-dll',type=Path)
args=parser.parse_args()
if args.port==18804:parser.error('Replay is forbidden on the production port')
if args.encoder_dll:
    pc_codec._native=ctypes.CDLL(str(args.encoder_dll.resolve()))
    pc_codec._native.encode.argtypes=[ctypes.c_char_p,ctypes.c_void_p]
full=(np.frombuffer(Path(args.image).read_bytes(),np.uint8).reshape(640,640,3) if Path(args.image).suffix=='.bgr' else cv2.imread(args.image))
h,w=full.shape[:2];assert h>=640 and w>=640
image=full[(h-640)//2:(h+640)//2,(w-640)//2:(w+640)//2].copy()
rng=np.random.default_rng(123);rows=[];compressor=zstd.ZstdCompressor(level=1);encoder=Encoder();base=None;base_seq=0
with socket.create_connection((args.host,args.port),3) as s:
    s.settimeout(3);s.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
    if args.send_buffer:s.setsockopt(socket.SOL_SOCKET,socket.SO_SNDBUF,args.send_buffer)
    actual_buffer=s.getsockopt(socket.SOL_SOCKET,socket.SO_SNDBUF)
    samples=[]
    for i in range(8):
        before=clock();s.sendall(Header(PING,sequence=i,send_us=before).pack());p=receive(s);after=clock()
        samples.append((after-before-(p.aux2-p.aux1),((p.aux1-before)+(p.aux2-after))//2))
    rtt,offset=min(samples);unc=max(1,(rtt+1)//2)
    s.sendall(Header(HELLO,width=640,height=640,desktop_width=2560,desktop_height=1440,
        clock_offset_us=offset,uncertainty_us=unc,flags=261).pack());assert receive(s).kind==ACK
    started=time.perf_counter();sequence=0
    while time.perf_counter()-started<args.seconds:
        sequence+=1;captured=clock()
        # Motion fixtures preserve original BGR precision and reveal bandwidth
        # use during pans. Seeded white noise tests incompressible fallback.
        raw=(rng.integers(0,256,image.shape,dtype=np.uint8) if args.noise else np.roll(image,sequence*3,axis=1)).tobytes()
        if args.filtered:codec,payload=encoder.encode(raw)
        else:payload=compressor.compress(raw);codec=ZSTD
        if base is not None and not args.filtered:
            delta=np.bitwise_xor(np.frombuffer(raw,np.uint8),np.frombuffer(base,np.uint8)).tobytes()
            candidate=compressor.compress(delta)
            if len(candidate)<len(payload):payload=candidate;codec=ZSTD_XOR
        if len(payload)>=len(raw):payload=raw;codec=RAW
        sent=clock();crc=zlib.crc32(raw)
        s.sendall(Header(FRAME,payload_len=len(payload),raw_len=RAW_SIZE,sequence=sequence,
            capture_us=captured,send_us=sent,clock_offset_us=offset,aux1=base_seq if codec==ZSTD_XOR else 0,
            width=640,height=640,desktop_width=2560,desktop_height=1440,crc=crc,codec=codec,uncertainty_us=unc).pack()+payload)
        ack=receive(s);assert ack.kind==ACK and ack.crc==crc and ack.flags&DECODED
        base=raw;base_seq=sequence;rows.append((len(payload),(clock()-captured)/1000,ack.flags,(sent-captured)/1000,(clock()-sent)/1000))
        time.sleep(max(0,1/args.fps-(clock()-captured)/1e6))
    elapsed=time.perf_counter()-started
    # Let the consumer finish its latest frame before the disconnect epoch.
    time.sleep(.1);s.sendall(Header(STATUS).pack())
encoder.close()
ages=np.array([r[1] for r in rows]);print(json.dumps({'fixture':'noise' if args.noise else 'horizontal_pan',
    'frames':len(rows),'elapsed_s':elapsed,'fps':len(rows)/elapsed,'bytes_per_frame':np.mean([r[0] for r in rows]),
    'source_to_ack_ms_p50':np.median(ages),'source_to_ack_ms_p95':np.percentile(ages,95),
    'encode_prepare_ms_p50':np.median([r[3] for r in rows]),'send_ack_ms_p50':np.median([r[4] for r in rows]),
    'send_buffer':actual_buffer,'published':sum(bool(r[2]&PUBLISHED) for r in rows)},indent=2))
