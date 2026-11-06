"""Native model/CLI compatibility smoke test on shared recorded input, SIM only."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import models


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--video',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();args.output.mkdir(parents=True,exist_ok=True)
    rows=[]
    for game in ('delta-force','cs2','apex','valorant'):
        profile=models.load_profile(game);models.check(profile)
        prefix=args.output/game
        options=argparse.Namespace(mode='sim',video=str(args.video.resolve()),max_frames=30,
                                  preview=False,passthrough=False,mouse=None,telemetry=str(prefix.resolve()),
                                  collect=None,sample_hz=2,mjpeg_roi=False)
        with prefix.with_suffix('.log').open('w') as log:
            subprocess.run(models.launch_command(profile,options),stdin=subprocess.DEVNULL,stdout=log,
                           stderr=subprocess.STDOUT,check=True,timeout=40)
        records=[json.loads(line) for line in prefix.with_suffix('.detections.jsonl').read_text().splitlines()]
        assert len(records)==30
        rows.append({'game':game,'frames':30,'engine_input':profile['contract']['input']['shape'],
                     'classes':profile['labels'],'note':'Compatibility only; input is recorded Delta footage, not game-specific accuracy data'})
    (args.output/'summary.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2))
    print(json.dumps(rows,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
