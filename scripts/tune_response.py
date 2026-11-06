"""Finite-grid response comparison against the unchanged neutral arena model."""
import argparse
import json
import math
from pathlib import Path
import statistics
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from arena.core import ArenaConfig
from arena.laws.ff_pi_acc import FFPiAccLaw
from arena.runner import run_one,aggregate,composite_score
from arena.scenarios import standard_suite

DELAY=64.3
SENSITIVITY=.52


def evaluate(response,cap,contexts,seeds,belief=SENSITIVITY,ff=1):
    rows=[]
    for delay,ratio,drop in contexts:
        result={}
        for scenario in standard_suite():
            per=[]
            for seed in seeds:
                cfg=ArenaConfig(s_true=SENSITIVITY,L_true=delay,h=1,fps=50,
                                noise_std=.5,duration=scenario.duration,drop_p=drop)
                law=FFPiAccLaw(pm_deg=90-40*response,i_frac=cap,ff_gain=ff)
                per.append(run_one(law,scenario,cfg,belief*ratio,DELAY,2,seed))
            result[scenario.name]={"agg":aggregate(per,scenario.kind)}
        step=[x['agg'] for x in result.values() if 'settle_ms' in x['agg']]
        track=[x['agg'] for x in result.values() if 'rmse_px' in x['agg']]
        rows.append({'delay':delay,'belief_ratio':ratio,'drop_p':drop,
                     'score':composite_score(result),'scenarios':result,
                     'step_settle':max(x['settle_ms'] for x in step),
                     'step_over':max(x['overshoot_px'] for x in step),
                     'track_rmse':statistics.mean(x['rmse_px'] for x in track),
                     'diverged':any(x['agg']['diverged'] for x in result.values())})
    return {'response':response,'integral_cap':cap,'feedforward':ff,'s_belief':belief,'delay_belief':DELAY,'rows':rows,
            'score':statistics.mean(x['score'] for x in rows),
            'worst_score':max(x['score'] for x in rows),
            'step_settle':max(x['step_settle'] for x in rows),
            'step_over':max(x['step_over'] for x in rows),
            'track_rmse':statistics.mean(x['track_rmse'] for x in rows),
            'diverged':any(x['diverged'] for x in rows)}


def summary(result):
    return {k:v for k,v in result.items() if k!='rows'}


def save(path,value):
    def clean(v):
        if isinstance(v,float) and not math.isfinite(v):return None
        if isinstance(v,dict):return {k:clean(x) for k,x in v.items()}
        if isinstance(v,list):return [clean(x) for x in v]
        return v
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(clean(value),indent=2,allow_nan=False))


def main():
    global DELAY
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',type=Path,default=ROOT/'build/response-search.json')
    parser.add_argument('--validate',action='store_true')
    parser.add_argument('--phase',choices=('search','extra','conservative','operating','feedforward'),default='search')
    parser.add_argument('--operating-delay',type=float,default=75)
    args=parser.parse_args()
    if args.phase=='feedforward':
        DELAY=75
        contexts=[(d,r,p) for d in (55,75,95) for r in (.7,1,1.3) for p in (0,.12)]
        results={}
        for response,cap,ff in ((.7,.02,.25),(.7,.1,.25),(.75,.02,.25),(.75,.1,.25)):
            result=evaluate(response,cap,contexts,(4,5),ff=ff)
            result['nominal']=evaluate(response,cap,[(75,1,0),(75,1,.12)],(1,2,3),ff=ff)
            results[f'{response}-{cap}-{ff}']=result
            save(args.output,results)
            print('feedforward',json.dumps(summary({k:v for k,v in result.items() if k!='nominal'})),flush=True)
        return
    if args.phase=='operating':
        operating=args.operating_delay
        if not math.isfinite(operating) or not 20<operating<=100:parser.error('operating-delay must be in (20,100]')
        report={'model':{'capture_delay_ms':64.3,'processing_ms_estimate':10.5,
                         'operating_delay_estimate_ms':operating,'fps':50,
                         's_true':SENSITIVITY,'h_ms':1,'noise_std':.5,'max_v':2},'validation':{}}
        contexts=[(d,r,p) for d in (operating-20,operating,operating+20)
                  for r in (.7,1,1.3) for p in (0,.12)]
        for name,response,cap,belief,delay_belief in [
            ('current',.8,.5,1,64.3),('calibrated_soft',.8,.5,SENSITIVITY,operating),
            ('fast_candidate',1,.1,SENSITIVITY,operating),
            ('balanced_candidate',.55,.005,SENSITIVITY,operating),
            ('conservative_candidate',.5,.02,SENSITIVITY,operating)]:
            DELAY=delay_belief
            result=evaluate(response,cap,contexts,(4,5),belief)
            result['nominal']=evaluate(response,cap,[(operating,1,0),(operating,1,.12)],(1,2,3),belief)
            report['validation'][name]=result
            save(args.output,report)
            print(name,json.dumps(summary({k:v for k,v in result.items() if k!='nominal'})),flush=True)
        return
    if args.phase!='search':
        contexts=[(delay,ratio,drop) for delay in (44.3,64.3,84.3)
                  for ratio in (.7,1,1.3) for drop in (0,.12)]
        candidates=((.8,0),(.9,0),(.95,0),(.8,.02),(.9,.02),(.95,.02))
        if args.phase=='conservative':candidates=((.5,.02),(.5,.1),(.55,.005),(.6,0))
        results={}
        for response,cap in candidates:
            result=evaluate(response,cap,contexts,(4,5))
            if args.phase=='conservative':
                result['nominal']=evaluate(response,cap,[(DELAY,1,0),(DELAY,1,.12)],(1,2,3))
            results[f'{response}-{cap}']=result
            save(args.output,results)
            print(args.phase,json.dumps(summary({k:v for k,v in result.items() if k!='nominal'})),flush=True)
        return
    nominal=[(DELAY,1,drop) for drop in (0,.12)]
    report={'model':{'delay_ms':DELAY,'fps':50,'h_ms':1,'s_true':SENSITIVITY,
                     'max_v':2,'noise_std':.5,
                     'note':'Sensitivity is a calibration-log estimate. Simulation is not real-game validation.'}}
    report['current']=evaluate(.8,.5,nominal,(1,),belief=1)
    report['calibrated_soft']=evaluate(.8,.5,nominal,(1,))
    report['calibrated_stock']=evaluate(1,1,nominal,(1,))
    print('CURRENT',json.dumps(summary(report['current'])),flush=True)
    print('CALIBRATED_SOFT',json.dumps(summary(report['calibrated_soft'])),flush=True)
    results=[]
    for response in (.6,.7,.8,.9,.95,1):
        for cap in (0,.02,.05,.1,.25,.5,1):
            result=evaluate(response,cap,nominal,(1,))
            results.append(result)
            if len(results)%7==0:print('SCREEN',len(results),json.dumps(summary(min(results,key=lambda x:x['score']))),flush=True)
    results.sort(key=lambda x:x['score'])
    report['screen']=results
    save(args.output,report)
    eligible=[r for r in results if not r['diverged'] and math.isfinite(r['step_settle'])
              and r['integral_cap']<=.5 and r['step_settle']<report['current']['step_settle']
              and r['step_over']<report['current']['step_over']]
    report['nominal_candidates']=[summary(r) for r in eligible[:8]]
    save(args.output,report)
    print('TOP',json.dumps(report['nominal_candidates']),flush=True)
    if not args.validate:return
    contexts=[(delay,ratio,drop) for delay in (44.3,64.3,84.3)
              for ratio in (.7,1,1.3) for drop in (0,.12)]
    report['validation']={}
    for name,r,cap,belief in [('current',.8,.5,1),('calibrated_soft',.8,.5,SENSITIVITY),
                             ('calibrated_stock',1,1,SENSITIVITY)]:
        result=evaluate(r,cap,contexts,(4,5),belief)
        report['validation'][name]=result
        save(args.output,report)
        print('VALIDATE',name,json.dumps(summary(result)),flush=True)
    tested=set()
    for candidate in eligible:
        key=(candidate['response'],candidate['integral_cap'])
        # Caps with identical coarse metrics may differ at mismatch; retain two
        # cap choices per response among the six validated candidates.
        if sum(r==key[0] for r,c in tested)>=2:continue
        tested.add(key)
        result=evaluate(*key,contexts,(4,5))
        report['validation'][f'candidate-{key[0]}-{key[1]}']=result
        save(args.output,report)
        print('VALIDATE','candidate',json.dumps(summary(result)),flush=True)
        if len(tested)>=6:break
    print('REPORT',args.output,flush=True)


if __name__=='__main__':main()
