"""Run the same full-resolution saved images at both native recognition sizes."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

import cv2

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import models


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--images',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--binary',type=Path)
    args=parser.parse_args()
    args.output.mkdir(parents=True,exist_ok=True)
    images=sorted(args.images.glob('frame-*.jpg'))
    assert len(images)==100
    video=args.output/'same-source.mkv'
    writer=cv2.VideoWriter(str(video),cv2.CAP_FFMPEG,cv2.VideoWriter_fourcc(*'FFV1'),50,(1920,1080))
    assert writer.isOpened()
    for path in images:
        frame=cv2.imread(str(path))
        assert frame is not None and frame.shape[:2]==(1080,1920)
        writer.write(frame)
    writer.release()
    results=[]
    for size in (640,1024):
        profile=models.load_profile(f'delta-force-{size}')
        prefix=args.output/f'native-{size}'
        options=argparse.Namespace(mode='sim',video=str(video.resolve()),max_frames=100,
                                  preview=False,passthrough=False,mouse=None,telemetry=str(prefix.resolve()),
                                  collect=None,sample_hz=2,mjpeg_roi=True)
        command=models.launch_command(profile,options)
        if args.binary:command[0]=str(args.binary.resolve())
        with prefix.with_suffix('.log').open('w') as log:
            subprocess.run(command,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=90)
        records=[json.loads(row) for row in prefix.with_suffix('.detections.jsonl').read_text().splitlines()]
        assert len(records)==100
        boxes=[box for row in records for box in row['boxes']]
        # Telemetry boxes are restored to full-source coordinates even in crop mode.
        center_x=records[0]['source_width']/2
        center_y=records[0]['source_height']/2
        results.append({'size':size,'frames':len(records),'detected_frames':sum(bool(row['boxes']) for row in records),
                        'boxes':len(boxes),'boxes_outside_previous_640_center':sum(
                            abs(box['cx']-center_x)>320 or abs(box['cy']-center_y)>320 for box in boxes),
                        'note':'Unlabeled counts; expanded area/context changes detections, not an accuracy score'})
    (args.output/'summary.json').write_text(json.dumps(results,indent=2))
    print(json.dumps(results,indent=2))


if __name__=='__main__':main()
