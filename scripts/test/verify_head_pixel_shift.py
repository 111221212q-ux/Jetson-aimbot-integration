"""Check actual selected aim points and reject invalid CLI shifts in SIM only."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys

import cv2

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import models


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--binary',type=Path,required=True)
    parser.add_argument('--video',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    args.output.mkdir(parents=True,exist_ok=True)
    profile=models.load_profile('delta-force')
    assert profile['contract']['input']['shape']==[1,3,640,640]
    # Isolate head-point geometry from the persistent body-part identity policy.
    profile['targets']=[target for target in profile['targets'] if target['label']=='head']
    profile['capture']['width']=profile['capture']['height']=640
    # Hold one real single-head frame still: moving/cut scenes can legitimately
    # select a different person when the aim point changes near the FOV boundary.
    source=cv2.VideoCapture(str(args.video.resolve()))
    source.set(cv2.CAP_PROP_POS_FRAMES,11)
    ok,head_frame=source.read();source.release()
    assert ok and head_frame.shape[:2]==(640,640)
    fixture=args.output/'static-head.mkv'
    writer=cv2.VideoWriter(str(fixture),cv2.CAP_FFMPEG,cv2.VideoWriter_fourcc(*'FFV1'),50,(640,640))
    assert writer.isOpened()
    for _ in range(100):writer.write(head_frame)
    writer.release()
    runs=[]
    for shift in (0,3):
        profile=deepcopy(profile)
        for target in profile['targets']:target['y_pixels']=shift if target['label']=='head' else 0
        prefix=args.output/f'shift-{shift}'
        options=argparse.Namespace(mode='sim',video=str(fixture.resolve()),max_frames=100,
                                  preview=False,passthrough=False,mouse=None,telemetry=str(prefix.resolve()),
                                  collect=None,sample_hz=2,mjpeg_roi=True)
        command=models.launch_command(profile,options)
        command[0]=str(args.binary.resolve())
        with prefix.with_suffix('.log').open('w') as log:
            subprocess.run(command,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=30)
        runs.append([json.loads(row) for row in prefix.with_suffix('.detections.jsonl').read_text().splitlines()])
    checked=0
    head=profile['labels'].index('head')
    for old,new in zip(*runs):
        if not (old['target'] and new['target'] and old['target_class']==new['target_class']==head
                and abs(old['confidence']-new['confidence'])<1e-5 and abs(old['dx']-new['dx'])<.01):continue
        boxes=[box for box in new['boxes'] if box['class']==head and abs(box['conf']-new['confidence'])<1e-5]
        assert boxes
        expected=min(3,boxes[0]['h']/2)
        assert abs(new['dy']-old['dy']-expected)<.01,(old['frame'],old['dy'],new['dy'],expected)
        checked+=1
    eligible=sum(row['target'] and row['target_class']==head for row in runs[0])
    assert checked==eligible and checked>0,(checked,eligible)
    # Test finite/bounds/order-count failures before opening any I/O.
    invalid=0
    base=models.launch_command(models.load_profile('delta-force'),options)
    base[0]=str(args.binary.resolve())
    if '--target-y-pixels' in base:
        position=base.index('--target-y-pixels');del base[position:position+2]
    for value in ('nan,0','3','3,0,1','1081,0'):
        result=subprocess.run(base+['--target-y-pixels',value],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=5)
        assert result.returncode!=0
        invalid+=1
    result={'head_points_verified':checked,'eligible_head_points':eligible,
            'downward_source_pixels':3,'invalid_cli_cases_rejected':invalid,
            'fixture':'one real single-head frame held still for100frames'}
    (args.output/'summary.json').write_text(json.dumps(result,indent=2))
    print(json.dumps(result,indent=2))


if __name__=='__main__':main()
