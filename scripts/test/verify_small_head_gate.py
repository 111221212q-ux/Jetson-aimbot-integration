"""Use real tiny/near single-head fixtures to verify the complete aim pipeline."""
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
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    args.output.mkdir(parents=True,exist_ok=True)
    root=models.ROOT
    recorded=[json.loads(row) for row in (root/'build/native-1024/recorded/native-640.detections.jsonl').read_text().splitlines()]
    profile=models.load_profile('delta-force')
    assert profile['contract']['input']['shape']==[1,3,640,640]
    head_id=profile['labels'].index('head')
    profile['capture']['width']=profile['capture']['height']=640
    profile['targets']=[target for target in profile['targets'] if target['label']=='head']
    results=[]
    for case in ('tiny','near'):
        selected=None
        for row in recorded:
            heads=[box for box in row['boxes'] if box['class']==head_id
                   and (box['cx']-960)**2+(box['cy']-540)**2<250**2]
            if len(heads)==1 and (heads[0]['h']<=12 if case=='tiny' else heads[0]['h']>=24):
                selected=row;break
        assert selected is not None
        image_path=root/f'build/jpeg-regression/input/frame-{selected["frame"]-1:03d}.jpg'
        frame=cv2.imread(str(image_path))
        assert frame is not None and frame.shape[:2]==(1080,1920)
        crop=frame[220:860,640:1280]
        video=args.output/f'{case}.mkv'
        writer=cv2.VideoWriter(str(video),cv2.CAP_FFMPEG,cv2.VideoWriter_fourcc(*'FFV1'),50,(640,640))
        assert writer.isOpened()
        for _ in range(30):writer.write(crop)
        writer.release()
        runs=[]
        for shift in (0,5):
            trial=deepcopy(profile)
            trial['targets'][0]['y_pixels']=shift
            trial['targets'][0]['y_pixels_min_height']=12
            prefix=args.output/f'{case}-shift{shift}'
            options=argparse.Namespace(mode='sim',video=str(video.resolve()),max_frames=30,
                                      preview=False,passthrough=False,mouse=None,telemetry=str(prefix.resolve()),
                                      collect=None,sample_hz=2,mjpeg_roi=True)
            command=models.launch_command(trial,options);command[0]=str(args.binary.resolve())
            with prefix.with_suffix('.log').open('w') as log:
                subprocess.run(command,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=20)
            runs.append([json.loads(row) for row in prefix.with_suffix('.detections.jsonl').read_text().splitlines()])
        expected=0 if case=='tiny' else 5
        heights=[]
        for baseline,gated in zip(*runs):
            assert baseline['target'] and gated['target'] and baseline['target_class']==gated['target_class']==head_id
            assert abs(baseline['dx']-gated['dx'])<.01 and abs(baseline['confidence']-gated['confidence'])<1e-5
            assert abs(gated['dy']-baseline['dy']-expected)<.01
            box=min(gated['boxes'],key=lambda box:abs(box['conf']-gated['confidence']))
            heights.append(box['h'])
        assert len(runs[0])==len(runs[1])==30
        assert all(h<=12 if case=='tiny' else h>=24 for h in heights)
        results.append({'case':case,'fixture':str(image_path),'head_height':heights[0],
                        'frames_verified':30,'extra_downward_pixels':expected})
    # Valid geometry/input means an ignored bad flag would run successfully.
    full=models.load_profile('delta-force');full['capture']['width']=full['capture']['height']=640
    base=models.launch_command(full,options);base[0]=str(args.binary.resolve())
    if '--target-y-min-height' in base:
        index=base.index('--target-y-min-height');del base[index:index+2]
    for invalid in ('nan,0','-1,0','12','641,0'):
        result=subprocess.run(base+['--target-y-min-height',invalid],stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=5)
        assert result.returncode!=0
    report={'cases':results,'invalid_cli_cases_rejected':4,
            'note':'Two real single-head images, each held still for30frames; not60independent examples'}
    (args.output/'summary.json').write_text(json.dumps(report,indent=2))
    print(json.dumps(report,indent=2))


if __name__=='__main__':main()
