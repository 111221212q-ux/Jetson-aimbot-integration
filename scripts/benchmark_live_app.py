"""Bounded simulation of the live camera path; emits no USB movement."""
import argparse
import json
from pathlib import Path
import resource
import statistics
import subprocess
import sys
import time

import models


def stat(values):
    values=sorted(values)
    return {'p50':statistics.median(values),'p95':values[int(.95*(len(values)-1))]}


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--binary',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--collection-only',action='store_true')
    args=p.parse_args()
    args.output.parent.mkdir(parents=True,exist_ok=True)
    results=[]
    for index,roi in enumerate(() if args.collection_only else (False,True,False,True)):
        prefix=args.output.parent/f'case-{index}'
        profile=models.load_profile('delta-force');profile['capture']['mjpeg_roi']=roi
        options=argparse.Namespace(mode='sim',video=None,max_frames=250,preview=False,
                                   passthrough=False,mouse=None,telemetry=str(prefix),
                                   collect=None,sample_hz=2,mjpeg_roi=False)
        command=models.launch_command(profile,options);command[0]=str(args.binary.resolve())
        before=resource.getrusage(resource.RUSAGE_CHILDREN);start=time.monotonic()
        with prefix.with_suffix('.log').open('w') as log:
            subprocess.run(command,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=20)
        wall=time.monotonic()-start;after=resource.getrusage(resource.RUSAGE_CHILDREN)
        records=[json.loads(line) for line in prefix.with_suffix('.detections.jsonl').read_text().splitlines()]
        assert len(records)==250
        measured=records[30:]
        assert records[-1]['image_width']==(640 if roi else 1920),'Requested backend did not remain active'
        result={'mjpeg_roi':roi,'frames':len(records),
                'fps':(len(measured)-1)*1e6/(measured[-1]['steady_us']-measured[0]['steady_us']),
                'processing_ms':stat([r['processing_ms'] for r in measured]),
                'roi_decode_ms':stat([r['roi_decode_ms'] for r in measured]),
                'roi_queue_ms':stat([r.get('roi_queue_ms',0) for r in measured]),
                'roi_dropped_frames':measured[-1].get('roi_dropped_frames',0),
                'roi_steady_dropped_frames':measured[-1].get('roi_dropped_frames',0)-measured[0].get('roi_dropped_frames',0),
                'cpu_cores':(after.ru_utime+after.ru_stime-before.ru_utime-before.ru_stime)/wall,
                'delivered_width':records[-1]['image_width'],'delivered_height':records[-1]['image_height']}
        results.append(result);args.output.write_text(json.dumps(results,indent=2))
        print(json.dumps(result),flush=True)
    if args.collection_only:
        import cv2
        prefix=args.output.parent/'collection'
        directory=args.output.parent/'collection-images';directory.mkdir(exist_ok=True)
        profile=models.load_profile('delta-force');profile['capture']['mjpeg_roi']=True
        options=argparse.Namespace(mode='sim',video=None,max_frames=60,preview=False,
                                   passthrough=False,mouse=None,telemetry=str(prefix),
                                   collect=str(directory),sample_hz=2,mjpeg_roi=True)
        command=models.launch_command(profile,options);command[0]=str(args.binary.resolve())
        with prefix.with_suffix('.log').open('w') as log:
            subprocess.run(command,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=15)
        records=[json.loads(x) for x in prefix.with_suffix('.detections.jsonl').read_text().splitlines()]
        images=list(directory.rglob('*.jpg'))
        assert len(records)==60 and records[-1]['image_width']==1920 and records[-1]['image_height']==1080
        assert images and all(cv2.imread(str(path)).shape[:2]==(1080,1920) for path in images)
        result={'full_frame_collection':True,'frames':60,'saved_images':len(images),'shape':[1920,1080]}
        args.output.with_name('collection-summary.json').write_text(json.dumps(result,indent=2))
        print(json.dumps(result),flush=True)


if __name__=='__main__':main()
