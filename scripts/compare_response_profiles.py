"""Compare bounded response preferences at the recorded operating point.

The HIP ratio is operator-selected. Candidate responses and FF scales are
bounded by the full scale of 1; the HIP multiplier saturates at that bound.
The default FF candidate is halfway to full scale. The stronger preference
uses the midpoint response toward full scale and the maximum FF retaining HIP1.25x.
This is a finite preference comparison, not physical calibration or a global optimum.
"""
import argparse
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from scripts import tune_response as t

def brief(result):
    value=t.summary(result)
    value['first_reach']=max(v['agg']['first_reach_ms'] for row in result['rows']
                             for v in row['scenarios'].values() if 'first_reach_ms' in v['agg'])
    return value

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--higher',action='store_true',help='Compare the stronger operator preference with the .8 response profile')
    args=parser.parse_args()
    t.DELAY=78.2
    hip_ratio=1.25
    nominal=[(t.DELAY,1,p) for p in (0,.12)]
    contexts=[(d,r,p) for d in (t.DELAY-20,t.DELAY,t.DELAY+20)
              for r in (.7,1,1.3) for p in (0,.12)]
    choices={'baseline':(.7,.1,.5),'response':(1/hip_ratio,.1,.5),
             'response_ff':(1/hip_ratio,.1,(.5+1)/2)}
    if args.higher:
        # Response is halfway from .8 to full1; FF is the highest ADS value
        # retaining the operator's HIP multiplier within full1.
        choices={'baseline':(.8,.1,.75),'response_ff':((.8+1)/2,.1,1/hip_ratio)}
    report={'model':{'delay_belief':t.DELAY,'s_true':t.SENSITIVITY,'fps':50,
                     'noise_px':.5,'max_v_px_ms':2,'hip_ratio':hip_ratio,
                     'hip_scale_cap':1},'screen':{},'validation':{}}
    for name,(r,cap,ff) in choices.items():
        value=t.evaluate(r,cap,nominal,(1,2,3),ff=ff)
        report['screen'][name]=value;t.save(args.output,report)
        print('nominal',name,json.dumps(brief(value)),flush=True)
    baseline=brief(report['screen']['baseline'])
    eligible=[name for name,value in report['screen'].items() if name!='baseline'
              and not value['diverged'] and brief(value)['first_reach']<baseline['first_reach']-(0 if args.higher else 1000/50)
              and value['track_rmse']<baseline['track_rmse']]
    if not eligible:raise RuntimeError('No candidate improves nominal first reach and tracking')
    selected=min(eligible,key=lambda name:report['screen'][name]['track_rmse'])
    report['selected']=selected
    for name in ('baseline',selected):
        r,cap,ff=choices[name]
        for mode,scale in (('ads',1),('hip',hip_ratio)):
            key=name+'_'+mode
            value=t.evaluate(min(r*scale,1),cap*scale,contexts,(4,5),ff=min(ff*scale,1))
            report['validation'][key]=value;t.save(args.output,report)
            print('validation',key,json.dumps(brief(value)),flush=True)
            if value['diverged']:raise RuntimeError('Divergence: '+key)
    r,cap,ff=choices[selected]
    report['control']={'response_scale':r,'integral_cap_scale':cap,'feedforward_scale':ff,
        'hip_response_scale':min(r*hip_ratio,1),'hip_integral_cap_scale':cap*hip_ratio,
        'hip_feedforward_scale':min(ff*hip_ratio,1)}
    t.save(args.output,report)
    print('CONTROL',json.dumps(report['control']),flush=True)

if __name__=='__main__':main()
