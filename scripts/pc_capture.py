"""Selectable native or GPU-resized game sender for the private USB link.

GPU-cropped DXGI frames are copied into an immutable latest slot. Compression and
the one-frame ACK exchange run separately, so inference/transport never accumulate
raw captures. Default auto mode follows the Nano console's selected game/source.
"""
from __future__ import annotations
import argparse
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass,field
import ctypes as C
from ctypes import wintypes as W
import json
from pathlib import Path
import socket
import sys
import threading
import time
import urllib.request

from pc_dxgi import Capture, clock_us
from pc_geometry import geometry,profile_geometry
from pc_codec import Encoder,frame_crc32
from pc_protocol import Header, receive, PING, PONG, HELLO, FRAME, ACK, STATUS, DECODED

GAMES={'delta-force':(1,{'deltaforceclient-win64-shipping.exe'}),
       'cs2':(2,{'cs2.exe'}), 'apex':(3,{'r5apex.exe','r5apex_dx12.exe'}),
       'valorant':(4,{'valorant-win64-shipping.exe'})}
BENCH_FLAG=4
CLOCK_SAMPLES=8
user32=C.WinDLL('user32');kernel=C.WinDLL('kernel32')
user32.GetForegroundWindow.restype=W.HWND
user32.GetWindowThreadProcessId.argtypes=[W.HWND,C.POINTER(W.DWORD)]
user32.GetClientRect.argtypes=[W.HWND,C.POINTER(W.RECT)]
user32.ClientToScreen.argtypes=[W.HWND,C.POINTER(W.POINT)]
kernel.OpenProcess.argtypes=[W.DWORD,W.BOOL,W.DWORD];kernel.OpenProcess.restype=W.HANDLE
kernel.QueryFullProcessImageNameW.argtypes=[W.HANDLE,W.DWORD,W.LPWSTR,C.POINTER(W.DWORD)]
kernel.CloseHandle.argtypes=[W.HANDLE]

def foreground(game,desktop_rect,expected):
    hwnd=user32.GetForegroundWindow();pid=W.DWORD()
    if not hwnd:return False
    user32.GetWindowThreadProcessId(hwnd,C.byref(pid))
    handle=kernel.OpenProcess(0x1000,False,pid.value)
    if not handle:return False
    try:
        name=C.create_unicode_buffer(32768);length=W.DWORD(len(name))
        if not kernel.QueryFullProcessImageNameW(handle,0,name,C.byref(length)):return False
        if Path(name.value).name.lower() not in GAMES[game][1]:return False
    finally:kernel.CloseHandle(handle)
    rect=W.RECT();point=W.POINT()
    if not user32.GetClientRect(hwnd,C.byref(rect)) or not user32.ClientToScreen(hwnd,C.byref(point)):return False
    return (rect.right-rect.left,rect.bottom-rect.top)==expected and (point.x,point.y)==(desktop_rect.left,desktop_rect.top)

@dataclass(frozen=True)
class Image:
    sequence:int
    capture_us:int
    raw:bytes
    game:str
    capture_done_us:int=field(default=0,kw_only=True)
    size:int=field(default=640,kw_only=True)
    crop_size:int=field(default=640,kw_only=True)
    generation:int=field(default=0,kw_only=True)

@dataclass(frozen=True)
class EncodedImage(Image):
    codec:int
    payload:bytes
    compress_ms:float
    crc:int
    encode_start_us:int=field(default=0,kw_only=True)
    encode_done_us:int=field(default=0,kw_only=True)
    encoded_published_us:int=field(default=0,kw_only=True)

def preparation_timing(item,sent):
    times=(item.capture_us,item.capture_done_us,item.encode_start_us,item.encode_done_us,item.encoded_published_us,sent)
    if not all(times) or any(a>b for a,b in zip(times,times[1:])):return {}
    names=('source_to_raw_ms','encoder_queue_ms','compress_ms','crc_and_publish_ms','encoded_wait_ms')
    return {name:(b-a)/1000 for name,a,b in zip(names,times,times[1:])}

class LatestEncoder:
    """Independent intra-frame encoder; network backpressure replaces its slot."""
    def __init__(self,source,stop,level):
        self.source=source;self.stop=stop;self.condition=threading.Condition();self._latest=None;self.error=None
        self.level=level;self.encoder=Encoder(level);self.thread=threading.Thread(target=self.run,daemon=True);self.thread.start()
    @property
    def game(self):return self.source.game
    @property
    def geometry(self):return self.source.geometry
    @property
    def generation(self):return self.source.generation
    @property
    def latest(self):return self._latest if self.source.latest is not None and self._latest is not None and self._latest.game==self.game and self._latest.generation==self.generation else None
    @property
    def frames(self):return self.source.frames
    @property
    def reason(self):return self.source.reason
    def next(self,after,timeout=.05):
        with self.condition:
            self.condition.wait_for(lambda:self.stop.is_set() or (self.latest is not None and self.latest.sequence>after),timeout)
            item=self.latest
            return item if item is not None and item.sequence>after else None
    def run(self):
        previous=0
        try:
            while not self.stop.is_set():
                item=self.source.next(previous)
                if item is None:continue
                previous=item.sequence
                if self.encoder.size!=item.size:self.encoder.close();self.encoder=Encoder(self.level,item.size)
                begin=clock_us();codec,payload=self.encoder.encode(item.raw);done=clock_us()
                crc=frame_crc32(item.raw);published=clock_us()
                encoded=EncodedImage(item.sequence,item.capture_us,item.raw,item.game,codec,payload,(done-begin)/1000,crc,
                    capture_done_us=item.capture_done_us,size=item.size,crop_size=item.crop_size,generation=item.generation,encode_start_us=begin,encode_done_us=done,encoded_published_us=published)
                with self.condition:self._latest=encoded;self.condition.notify_all()
        except Exception as error:
            self.error=str(error);self.stop.set()
        finally:self.encoder.close()

class LatestCapture:
    def __init__(self,stop,game,desktop,monitor,bench=False,size=640,crop_size=640):
        geometry(size,crop_size)
        self.stop=stop;self._settings=(game,size,crop_size);self.generation=0;self.desktop=desktop;self.monitor=monitor;self.bench=bench
        self.condition=threading.Condition();self.latest=None;self.frames=0;self.reason='starting'
        self.thread=threading.Thread(target=self.run,daemon=True);self.thread.start()

    @property
    def game(self):return self._settings[0]
    @property
    def geometry(self):return self._settings[1:]
    def configure(self,game,size=640,crop_size=640):
        geometry(size,crop_size)
        with self.condition:
            settings=(game,size,crop_size)
            if settings!=self._settings:self.latest=None;self.generation+=1
            self._settings=settings;self.condition.notify_all()

    def invalidate(self,reason):
        with self.condition:self.latest=None;self.reason=reason;self.condition.notify_all()

    def next(self,after,timeout=.05):
        with self.condition:
            self.condition.wait_for(lambda:self.stop.is_set() or (self.latest is not None and self.latest.sequence>after),timeout)
            return self.latest if self.latest is not None and self.latest.sequence>after else None

    def run(self):
        # DPI awareness affects this capture thread only, not other applications.
        try:user32.SetThreadDpiAwarenessContext(C.c_void_p(-4))
        except (AttributeError,OSError):pass
        capture=None;was_active=False;activation_us=0;last_generation=-1
        try:
            while not self.stop.is_set():
                settings=self._settings;game,size,crop_size=settings;generation=self.generation
                if generation!=last_generation:was_active=False;last_generation=generation
                if game is None:
                    self.invalidate('Nano is using the capture card');self.stop.wait(.05);continue
                try:
                    if capture is not None and (capture.size,capture.crop_size)!=(size,crop_size):
                        capture.close();capture=None
                    if capture is None:capture=Capture(self.monitor,self.desktop,size,crop_size)
                    active=self.bench or foreground(game,capture.desktop_rect,self.desktop)
                    if not active:
                        was_active=False;self.invalidate('game is not foreground or native fullscreen');self.stop.wait(.02);continue
                    if not was_active:activation_us=clock_us();was_active=True
                    frame=capture.next()
                    if not frame:continue
                    raw,captured,available=frame
                    # Discard a pre-activation compositor surface during focus changes.
                    if not self.bench and (captured<activation_us or not foreground(game,capture.desktop_rect,self.desktop)):
                        continue
                    if captured>available:
                        # A future present farther than two refresh periods is invalid.
                        if captured-available>2e6/max(1,capture.refresh):raise ValueError('Future DXGI timestamp')
                        captured=available
                    with self.condition:
                        if settings!=self._settings or generation!=self.generation:continue
                        self.frames+=1;self.latest=Image(self.frames,captured,raw,game,capture_done_us=available,size=size,crop_size=crop_size,generation=generation)
                        self.reason=f'capturing {crop_size} to {size}';self.condition.notify_all()
                except (OSError,ValueError) as error:
                    self.invalidate(str(error));was_active=False
                    if capture:capture.close();capture=None
                    self.stop.wait(.5)
        finally:
            if capture:capture.close()
            self.invalidate('stopped')

def clock_sample(sock,sequence):
    before=clock_us();sock.sendall(Header(PING,sequence=sequence,send_us=before).pack())
    reply=receive(sock);after=clock_us()
    if reply.kind!=PONG or reply.sequence!=sequence or reply.send_us!=before:raise ValueError('Clock response mismatch')
    rtt=(after-before)-(reply.aux2-reply.aux1)
    return rtt,((reply.aux1-before)+(reply.aux2-after))//2

def negotiate_clock(sock,game,desktop,bench,size,crop_size,samples):
    _,_,version=geometry(size,crop_size)
    samples=[sample for sample in samples if sample[0]>=0]
    if not samples:raise ValueError('No valid clock sample')
    rtt,offset=min(samples)
    uncertainty=max(1,(rtt+1)//2)
    if uncertainty>10000:raise ValueError('Private-link clock uncertainty exceeds10ms')
    hello=Header(HELLO,version=version,aux1=crop_size if version==2 else 0,width=size,height=size,desktop_width=desktop[0],desktop_height=desktop[1],
                 clock_offset_us=offset,uncertainty_us=uncertainty,
                 flags=1|(GAMES[game][0]<<8)|(BENCH_FLAG if bench else 0))
    sock.sendall(hello.pack());ack=receive(sock)
    if ack.kind!=ACK or ack.version!=version or (ack.width,ack.height)!=(size,size):raise ValueError('Source negotiation failed')
    return offset,uncertainty,ack.aux2

def sync_clock(sock,game,desktop,bench,size=640,crop_size=640):
    samples=[clock_sample(sock,sequence) for sequence in range(1,CLOCK_SAMPLES+1)]
    return negotiate_clock(sock,game,desktop,bench,size,crop_size,samples)

def session(args,capture,stop,metrics,totals,game):
    size,crop_size=capture.geometry;generation=capture.generation;_,_,version=geometry(size,crop_size)
    with socket.create_connection((args.host,args.port),timeout=2) as sock:
        sock.settimeout(1);sock.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
        offset,uncertainty,budget=sync_clock(sock,game,tuple(args.desktop),args.bench_desktop,size,crop_size)
        args.last_budget=budget
        sequence=0;last_source=0;next_due_us=0
        clock_samples=[]
        ping_period=min(args.sync_interval,.5)/CLOCK_SAMPLES
        last_ping=time.monotonic()
        while not stop.is_set() and capture.game==game and capture.generation==generation and time.monotonic()<args.deadline:
            # Distribute clock samples across frames while keeping idle links alive.
            if time.monotonic()-last_ping>=ping_period:
                clock_samples.append(clock_sample(sock,len(clock_samples)+1))
                if len(clock_samples)==CLOCK_SAMPLES:
                    offset,uncertainty,budget=negotiate_clock(sock,game,tuple(args.desktop),args.bench_desktop,size,crop_size,clock_samples)
                    clock_samples.clear()
                last_ping=time.monotonic()
            item=capture.next(last_source)
            if item is None:
                if capture.latest is None:
                    sock.sendall(Header(STATUS).pack());return
                continue
            if item.game!=game or item.generation!=generation:return
            last_source=item.sequence
            if clock_us()-item.capture_us>=budget:continue
            # Source events pace the rate. Windows timed sleeps can quantize a
            # sub-frame wait; a capture-time phase accumulator never fabricates
            # frames and naturally skips obsolete slots after transport stalls.
            period_us=1000000/args.fps
            if item.capture_us<next_due_us:continue
            if next_due_us==0 or item.capture_us-next_due_us>period_us:next_due_us=item.capture_us
            next_due_us+=period_us
            if item.game!=game or item.generation!=generation or capture.generation!=generation or capture.latest is None:return
            raw=item.raw;encoded=item.payload;codec=item.codec
            compressed=clock_us()
            if compressed-item.capture_us>=budget:continue
            sequence+=1
            if sequence>=(1<<63):return
            crc=item.crc;sent=clock_us()
            header=Header(FRAME,version=version,aux1=crop_size if version==2 else 0,payload_len=len(encoded),raw_len=len(raw),sequence=sequence,
                capture_us=item.capture_us,send_us=sent,clock_offset_us=offset,
                width=size,height=size,
                desktop_width=args.desktop[0],desktop_height=args.desktop[1],crc=crc,codec=codec,
                uncertainty_us=uncertainty)
            sock.sendall(header.pack()+encoded);ack=receive(sock);finished=clock_us()
            if ack.kind!=ACK or ack.sequence!=sequence or ack.crc!=crc or not ack.flags&DECODED:
                raise ValueError('Frame ACK/CRC mismatch')
            totals['sent']+=1;totals['bytes']+=len(encoded)
            record={'source_sequence':item.sequence,'sequence':sequence,'codec':codec,
                'bytes':len(encoded),'capture_us':item.capture_us,'available_age_ms':(sent-item.capture_us)/1000,
                'compress_ms':item.compress_ms,'send_ack_ms':(finished-sent)/1000,
                'clock_uncertainty_us':uncertainty,'published':bool(ack.flags&2),'crc':crc}
            record.update(preparation_timing(item,sent))
            record['nano_header_to_ack_ms']=(ack.aux2-ack.aux1)/1000
            record['ack_transport_and_schedule_ms']=(finished-sent-(ack.aux2-ack.aux1))/1000
            metrics.append(record)
            if args.telemetry:
                with args.telemetry.open('a',encoding='utf-8') as log:log.write(json.dumps(record)+'\n')
            if args.first_raw and ack.flags&2 and not totals['first_saved']:
                Path(args.first_raw).write_bytes(raw);totals['first_saved']=True
            if time.monotonic()-totals['status_at']>=1:
                queue_status(args,capture,metrics,totals);totals['status_at']=time.monotonic()

def write_status(args,source,metrics,totals):
    size,crop=source.geometry
    capture_name=f'dxgi-native{size}' if size==crop else f'dxgi-area{size}'
    snapshot={'source':capture_name+'-lossless','input_size':size,'crop_size':crop,'game':source.game,'state':source.reason,
        'captured':source.frames,'sent':totals['sent'],'bytes':totals['bytes'],
        'elapsed_s':time.monotonic()-totals['started'],'recent_errors':list(totals['errors']),
        'frames':list(metrics)}
    args.status.parent.mkdir(parents=True,exist_ok=True)
    temporary=args.status.with_suffix('.tmp');temporary.write_text(json.dumps(snapshot,indent=2));temporary.replace(args.status)

def queue_status(args,source,metrics,totals):
    executor=getattr(args,'status_executor',None)
    if executor is None:return write_status(args,source,metrics,totals)
    pending=getattr(args,'status_future',None)
    if pending is not None:
        if not pending.done():return
        try:pending.result()
        except OSError as error:totals['errors'].append('Status write: '+str(error))
    # One in-flight diagnostic write, no accumulating queue on slow storage.
    args.status_future=executor.submit(write_status,args,source,tuple(metrics),dict(totals))

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host',default='192.168.55.1');parser.add_argument('--port',type=int,default=18804)
    parser.add_argument('--game',choices=['auto',*GAMES],default='auto')
    parser.add_argument('--desktop',type=int,nargs=2,default=[2560,1440]);parser.add_argument('--monitor',type=int,default=0)
    parser.add_argument('--input-size',type=int,default=640);parser.add_argument('--crop-size',type=int,default=640)
    parser.add_argument('--fps',type=int,default=120);parser.add_argument('--level',type=int,choices=[1,2,3],default=1)
    parser.add_argument('--seconds',type=float,default=0);parser.add_argument('--sync-interval',type=float,default=1)
    parser.add_argument('--status',type=Path,default=Path(__file__).resolve().parents[1]/'build/pc-input/sender-status.json')
    parser.add_argument('--first-raw')
    parser.add_argument('--telemetry',type=Path)
    parser.add_argument('--bench-desktop',action='store_true')
    args=parser.parse_args()
    try:geometry(args.input_size,args.crop_size)
    except ValueError as error:parser.error(str(error))
    if not 1<=args.fps<=240 or args.sync_interval<=0 or min(args.desktop)<640:parser.error('Invalid capture geometry/rate')
    if args.bench_desktop and args.port==18804:parser.error('Desktop benchmark must use a separate probe port')
    # Scheduled tasks can start below normal priority. Capture runs at ordinary
    # application priority so foreground rendering cannot indefinitely defer it.
    kernel.GetCurrentProcess.restype=W.HANDLE
    kernel.SetPriorityClass.argtypes=[W.HANDLE,W.DWORD]
    if not kernel.SetPriorityClass(kernel.GetCurrentProcess(),0x20):
        raise OSError('Cannot select normal capture-process priority')
    # Keep Python-side capture/network handoff below the8.33ms120Hz frame budget.
    # This setting and the timer request apply to this sender process only.
    old_switch_interval=sys.getswitchinterval();sys.setswitchinterval(.001)
    stop=threading.Event();metrics=deque(maxlen=240);start=time.monotonic();errors=deque(maxlen=10)
    args.deadline=start+args.seconds if args.seconds>0 else float('inf')
    args.last_budget=40000
    totals={'sent':0,'bytes':0,'first_saved':False,'status_at':0,'started':start,'errors':errors}
    if args.telemetry:args.telemetry.parent.mkdir(parents=True,exist_ok=True)
    source=LatestCapture(stop,None if args.game=='auto' else args.game,tuple(args.desktop),args.monitor,args.bench_desktop,args.input_size,args.crop_size)
    encoded=LatestEncoder(source,stop,args.level)
    timer=C.WinDLL('winmm');timer.timeBeginPeriod(1)
    args.status_executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix='capture-status')
    # The private USB endpoint must not pass through Windows proxy discovery.
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    def configure():
        while not stop.is_set():
            try:
                with opener.open(f'http://{args.host}:8765/api/state',timeout=2) as reply:state=json.load(reply)
                service=state.get('service',{})
                game=service.get('game')
                if 'pc_geometry' in service:
                    active=service['pc_geometry']
                    if active is not None and game in GAMES:source.configure(game,*active)
                    else:source.configure(None)
                else:
                    profile=next((entry['profile'] for entry in state.get('games',[]) if entry['id']==game),{})
                    size,crop_size,_=profile_geometry(profile)
                    source.configure(game if game in GAMES and profile.get('capture',{}).get('source')=='pc' else None,size,crop_size)
            except (OSError,ValueError,KeyError,TypeError):source.configure(None)
            stop.wait(2)
    if args.game=='auto':threading.Thread(target=configure,daemon=True).start()
    try:
        while not stop.is_set() and (args.seconds<=0 or time.monotonic()-start<args.seconds):
            game=source.game
            current=source.latest
            if not game or current is None or clock_us()-current.capture_us>=args.last_budget:
                if time.monotonic()-totals['status_at']>=1:
                    queue_status(args,source,metrics,totals);totals['status_at']=time.monotonic()
                stop.wait(.05);continue
            try:session(args,encoded,stop,metrics,totals,game)
            except (OSError,ValueError,EOFError) as error:errors.append(str(error));stop.wait(.5)
            finally:
                queue_status(args,source,metrics,totals)
        if encoded.error:raise RuntimeError('Lossless encoder failed: '+encoded.error)
    except KeyboardInterrupt:pass
    finally:
        stop.set();source.thread.join(timeout=3);encoded.thread.join(timeout=3);timer.timeEndPeriod(1);sys.setswitchinterval(old_switch_interval)
        args.status_executor.shutdown(wait=True)
        write_status(args,source,metrics,totals)
        print(json.dumps({'captured':source.frames,'sent':totals['sent'],
                         'elapsed_s':time.monotonic()-start,'recent_errors':list(errors)},indent=2),flush=True)

if __name__=='__main__':main()
