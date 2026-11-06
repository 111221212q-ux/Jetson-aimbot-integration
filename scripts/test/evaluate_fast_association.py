"""Synthetic identity/coverage comparison; no camera, HID, or live output.

Noise .5 source pixels, 50 FPS and drop .12 match the arena diagnostic model.
Zero external velocity isolates acquisition; oracle velocity bounds the benefit
when the controller already knows the target motion. Neither is a game accuracy test.
"""
import argparse
from collections import defaultdict
import json
import math
from pathlib import Path
import random
import subprocess


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--binary',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    lines=[];truth=[]
    # Each target stays inside the capture ROI and reverses at its boundary.
    for width in (6,10,16):
        for speed in (.25,.5,1,1.5,2):
            for drop in (0,.12):
                for pan in (False,True):
                    for neighbour in ('isolated','stationary','parallel'):
                        for external in ('cold','oracle'):
                            for seed in (1,2,3):
                                rng=random.Random(seed);lines.append('R')
                                x=0.;direction=1
                                for frame in range(80):
                                    t=frame*20
                                    if frame:
                                        x+=direction*speed*20
                                        if x>180:x=360-x;direction=-1
                                        if x<-180:x=-360-x;direction=1
                                    camera=30*math.sin(t/150) if pan else 0
                                    items=[]
                                    target_present=rng.random()>=drop
                                    if target_present:items.append((0,x-camera+rng.gauss(0,.5),rng.gauss(0,.5)))
                                    if neighbour=='stationary':items.append((1,90-camera+rng.gauss(0,.5),rng.gauss(0,.5)))
                                    if neighbour=='parallel':items.append((1,x+80-camera+rng.gauss(0,.5),rng.gauss(0,.5)))
                                    rng.shuffle(items)
                                    velocity=direction*speed if external=='oracle' else 0
                                    row=['F',t,1,300,200,camera,0,velocity,0,2,len(items)]
                                    for _,cx,cy in items:row += [1,0,cx,cy,width,width*1.25,cx,cy,.8]
                                    lines.append(' '.join(map(str,row)))
                                    truth.append((neighbour,external,speed,width,drop,target_present,[i[0] for i in items]))
    result=subprocess.run([str(args.binary.resolve())],input='\n'.join(lines)+'\n',text=True,
                          stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=True,timeout=60)
    output=result.stdout.splitlines()
    if len(output)!=len(truth):raise RuntimeError('Replay/frame count mismatch')
    summary=defaultdict(lambda:{'frames':0,'target_present':0,'baseline_correct':0,'fast_correct':0,
                               'baseline_wrong':0,'fast_wrong':0,'baseline_missing':0,'fast_missing':0,
                               'selection_disagreements':0})
    for prediction,record in zip(output,truth):
        neighbour,external,speed,width,drop,present,ids=record
        old,new,_=map(int,prediction.split())
        for key in (f'{neighbour}/{external}',f'{neighbour}/{external}/speed={speed}'):
            row=summary[key];row['frames']+=1;row['target_present']+=present
            row['selection_disagreements']+=old!=new
            for label,index in (('baseline',old),('fast',new)):
                if index<0:row[label+'_missing']+=1
                elif index>=len(ids):raise RuntimeError('Invalid selected index')
                elif ids[index]==0:row[label+'_correct']+=1
                else:row[label+'_wrong']+=1
    report={'note':__doc__,'frames':len(truth),'groups':dict(summary)}
    for key,row in summary.items():
        if key.startswith(('stationary/','parallel/')) and row['selection_disagreements']:
            raise AssertionError('Multi-target selection differs from frozen baseline: '+key)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,indent=2))
    for key,row in summary.items():
        if '/speed=' not in key:print(key,json.dumps(row),flush=True)


if __name__=='__main__':main()
