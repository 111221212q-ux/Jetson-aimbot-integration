"""Compare live native640/native1024 SIM paths; camera must be exclusive."""
import argparse
import json
from pathlib import Path
import resource
import statistics
import subprocess
import time

import models


def stats(values):
    values=sorted(values)
    return {'p50':statistics.median(values),'p95':values[int(.95*(len(values)-1))]}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--frames',type=int,default=300)
    parser.add_argument('--binary',type=Path)
    args=parser.parse_args()
    if not 100<=args.frames<=1000:parser.error('frames100..1000')
    args.output.parent.mkdir(parents=True,exist_ok=True)
    results=[]
    for index,size in enumerate((640,1024,640,1024)):
        profile=models.load_profile(f'delta-force-{size}')
        assert profile['contract']['input']['shape']==[1,3,size,size]
        prefix=args.output.parent/f'case-{index}-{size}'
        options=argparse.Namespace(mode='sim',video=None,max_frames=args.frames,
                                  preview=False,passthrough=False,mouse=None,telemetry=str(prefix),
                                  collect=None,sample_hz=2,mjpeg_roi=True)
        command=models.launch_command(profile,options)
        if args.binary:command[0]=str(args.binary.resolve())
        before=resource.getrusage(resource.RUSAGE_CHILDREN)
        start=time.monotonic()
        with prefix.with_suffix('.log').open('w') as log:
            subprocess.run(command,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=45)
        wall=time.monotonic()-start
        after=resource.getrusage(resource.RUSAGE_CHILDREN)
        records=[json.loads(row) for row in prefix.with_suffix('.detections.jsonl').read_text().splitlines()]
        assert len(records)==args.frames
        measured=records[30:]
        assert all((row['image_width'],row['image_height'])==(size,size) for row in measured)
        result={'size':size,'frames':len(records),
                'fps':(len(measured)-1)*1e6/(measured[-1]['steady_us']-measured[0]['steady_us']),
                'processing_ms':stats([row['processing_ms'] for row in measured]),
                'roi_decode_ms':stats([row['roi_decode_ms'] for row in measured]),
                'roi_queue_ms':stats([row['roi_queue_ms'] for row in measured]),
                'steady_overwritten_frames':measured[-1]['roi_dropped_frames']-measured[0]['roi_dropped_frames'],
                'cpu_cores':(after.ru_utime+after.ru_stime-before.ru_utime-before.ru_stime)/wall,
                'detection_frames':sum(bool(row['boxes']) for row in measured)}
        results.append(result)
        args.output.write_text(json.dumps(results,indent=2))
        print(json.dumps(result),flush=True)


if __name__=='__main__':main()
