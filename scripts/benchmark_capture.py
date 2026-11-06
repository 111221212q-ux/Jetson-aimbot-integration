"""Bounded Gst source-pad to appsink profiling. Not glass-to-glass latency."""
import argparse
import json
from pathlib import Path
import statistics
import subprocess
import sys
import time

CASES={
    'cpu-720-full':'jpegdec ! videoconvert ! video/x-raw,format=BGR',
    'turbo-roi':'identity',
    'cpu-direct-bgr':'jpegdec ! video/x-raw,format=BGR',
    'cpu-direct-bgr-crop':'jpegdec ! video/x-raw,format=BGR ! videocrop left=640 right=640 top=220 bottom=220',
    'cpu-i420-crop':'jpegdec ! video/x-raw,format=I420 ! videocrop left=640 right=640 top=220 bottom=220 ! videoconvert ! video/x-raw,format=BGR,width=640,height=640',
    'cpu-full':'jpegdec ! videoconvert ! video/x-raw,format=BGR',
    'cpu-crop':'jpegdec ! videocrop left=640 right=640 top=220 bottom=220 ! videoconvert ! video/x-raw,format=BGR,width=640,height=640',
    'nvidia-full':'nvjpegdec ! video/x-raw(memory:NVMM) ! nvvidconv output-buffers=2 ! video/x-raw,format=BGRx ! videoconvert ! video/x-raw,format=BGR',
    'nvidia-crop':'nvjpegdec ! video/x-raw(memory:NVMM) ! nvvidconv left=640 right=1280 top=220 bottom=860 output-buffers=2 ! video/x-raw,format=BGRx,width=640,height=640 ! videoconvert ! video/x-raw,format=BGR',
    'nvidia-system-crop':'nvjpegdec ! video/x-raw,format=I420 ! videocrop left=640 right=640 top=220 bottom=220 ! videoconvert ! video/x-raw,format=BGR,width=640,height=640',
    'nvidia-jpeg-full':'nvjpegdec mjpegdecode=false ! video/x-raw(memory:NVMM) ! nvvidconv output-buffers=2 ! video/x-raw,format=BGRx ! videoconvert ! video/x-raw,format=BGR',
    'nvidia-jpeg-crop':'nvjpegdec mjpegdecode=false ! video/x-raw(memory:NVMM) ! nvvidconv left=640 right=1280 top=220 bottom=860 output-buffers=2 ! video/x-raw,format=BGRx,width=640,height=640 ! videoconvert ! video/x-raw,format=BGR',
    'nvidia-jpeg-system-crop':'nvjpegdec mjpegdecode=false ! video/x-raw,format=I420 ! videocrop left=640 right=640 top=220 bottom=220 ! videoconvert ! video/x-raw,format=BGR,width=640,height=640',
}


def stats(values):
    values=sorted(values)
    if not values:return None
    return {'n':len(values),'p50':statistics.median(values),
            'p95':values[min(len(values)-1,int(.95*(len(values)-1)))],
            'max':max(values)}


def run_case(name,frames):
    import gi
    gi.require_version('Gst','1.0')
    from gi.repository import Gst
    Gst.init(None)
    decoder=None;decoder_state=None
    if name=='turbo-roi':
        import ctypes
        decoder=ctypes.CDLL(str(Path(__file__).resolve().parents[1]/'build/libjpeg-roi-bench.so'))
        decoder.roi_create.restype=ctypes.c_void_p
        decoder.roi_decode.argtypes=(ctypes.c_void_p,ctypes.c_void_p,ctypes.c_size_t)
        decoder.roi_free.argtypes=(ctypes.c_void_p,)
        decoder_state=decoder.roi_create()
    width,height,fps=(1280,720,60) if name=='cpu-720-full' else (1920,1080,50)
    description=(f'v4l2src name=source device=/dev/video0 ! image/jpeg,width={width},height={height},framerate={fps}/1 ! '
                 +CASES[name]+' ! appsink name=sink drop=true max-buffers=1 sync=false')
    pipeline=Gst.parse_launch(description)
    sink=pipeline.get_by_name('sink')
    arrivals={}
    def probe(pad,info):
        buf=info.get_buffer()
        if buf is not None:
            arrivals[buf.pts]=time.monotonic_ns()
            if len(arrivals)>1000:arrivals.pop(next(iter(arrivals)))
        return Gst.PadProbeReturn.OK
    pipeline.get_by_name('source').get_static_pad('src').add_probe(Gst.PadProbeType.BUFFER,probe)
    times=[];transit=[];ages=[];pts_values=[];shape=None
    start=time.monotonic();cpu_start=time.process_time()
    pipeline.set_state(Gst.State.PLAYING)
    try:
        seen=0
        while len(times)<frames and time.monotonic()-start<12:
            sample=sink.emit('try-pull-sample',Gst.SECOND)
            if sample is None:
                message=pipeline.get_bus().pop_filtered(Gst.MessageType.ERROR)
                if message:
                    error,debug=message.parse_error()
                    raise RuntimeError(str(error)+' '+str(debug))
                continue
            seen+=1
            if seen<=20:continue
            now=time.monotonic_ns()
            buf=sample.get_buffer();caps=sample.get_caps().get_structure(0)
            if decoder:
                data=buf.extract_dup(0,buf.get_size())
                if not decoder.roi_decode(decoder_state,ctypes.c_char_p(data),len(data)):
                    raise RuntimeError('ROI decode failed')
                now=time.monotonic_ns()
                shape=[640,640,'BGR']
            else:shape=[caps.get_value('width'),caps.get_value('height'),caps.get_value('format')]
            times.append(now);pts_values.append(buf.pts)
            if buf.pts in arrivals:transit.append((now-arrivals.pop(buf.pts))/1e6)
            clock=pipeline.get_clock()
            if clock and buf.pts!=Gst.CLOCK_TIME_NONE:
                age=(clock.get_time()-pipeline.get_base_time()-buf.pts)/1e6
                if -100<age<1000:ages.append(age)
        if len(times)!=frames:raise RuntimeError(f'Only {len(times)} output frames')
    finally:
        pipeline.set_state(Gst.State.NULL)
        if decoder:decoder.roi_free(decoder_state)
    elapsed=time.monotonic()-start
    return {'case':name,'pipeline':description,'frames':len(times),'shape':shape,
            'fps':(len(times)-1)*1e9/(times[-1]-times[0]),
            'source_to_sink_ms':stats(transit),'pts_age_ms':stats(ages),
            'cpu_core_equivalents':(time.process_time()-cpu_start)/elapsed,
            'pts_unique':len(set(pts_values)),
            'pts_frame_gap_ms':stats([(b-a)/1e6 for a,b in zip(pts_values,pts_values[1:])])}


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--case',choices=CASES)
    p.add_argument('--frames',type=int,default=150)
    p.add_argument('--cases',default=','.join(CASES))
    p.add_argument('--output',type=Path,required=True)
    args=p.parse_args()
    if not 30<=args.frames<=400:p.error('frames must be30..400')
    args.output.parent.mkdir(parents=True,exist_ok=True)
    if args.case:
        result=run_case(args.case,args.frames)
        args.output.write_text(json.dumps(result,indent=2))
        print(json.dumps(result),flush=True)
        return
    rows=[]
    selected=args.cases.split(',')
    if any(name not in CASES for name in selected):p.error('Unknown case')
    for name in selected:
        output=args.output.parent/(name+'.json')
        command=[sys.executable,str(Path(__file__).resolve()),'--case',name,
                 '--frames',str(args.frames),'--output',str(output)]
        try:
            with output.with_suffix('.log').open('w') as log:
                completed=subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,timeout=18)
            if completed.returncode:raise RuntimeError(f'exit{completed.returncode}; see {output.with_suffix(".log")}')
            rows.append(json.loads(output.read_text()))
        except Exception as e:rows.append({'case':name,'error':str(e)})
        args.output.write_text(json.dumps(rows,indent=2))
        print(json.dumps(rows[-1]),flush=True)


if __name__=='__main__':main()
