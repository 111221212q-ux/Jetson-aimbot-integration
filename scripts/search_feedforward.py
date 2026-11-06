"""Screen static response and edge-of-band rebound before full tracking validation."""
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from arena.scenarios import standard_suite
from arena.runner import run_one
from arena.core import ArenaConfig
from arena.laws.ff_pi_acc import FFPiAccLaw
from tune_response import save

root=Path(__file__).resolve().parents[1]
results=[]
for response in (.7,.8,.9,1):
    for cap in (.005,.02,.1):
        for ff in (0,.25,.5,.75,1):
            nominal=[];stress=[]
            for delay,ratio,drop,seed in ((75,1,0,1),(75,1,.12,1),
                                           (55,.7,.12,4),(95,.7,.12,4)):
                for sc in standard_suite()[:2]:
                    cfg=ArenaConfig(s_true=.52,L_true=delay,h=1,fps=50,noise_std=.5,
                                    duration=sc.duration,drop_p=drop)
                    m=run_one(FFPiAccLaw(pm_deg=90-40*response,i_frac=cap,ff_gain=ff),
                              sc,cfg,.52*ratio,75,2,seed)
                    (nominal if ratio==1 else stress).append(m)
            row={'response':response,'integral_cap':cap,'feedforward':ff,
                 'first_reach':max(m['first_reach_ms'] for m in nominal),
                 'settle':max(m['settle_ms'] for m in nominal),
                 'over':max(m['overshoot_px'] for m in nominal),
                 'stress_settle':max(m['settle_ms'] for m in stress),
                 'stress_over':max(m['overshoot_px'] for m in stress)}
            results.append(row)
save(root/'build/feedforward-screen.json',results)
eligible=[r for r in results if r['first_reach']<355 and r['settle']<1059
          and r['over']<16.55 and r['stress_settle']<1200 and r['stress_over']<25.71]
print('ELIGIBLE',json.dumps(sorted(eligible,key=lambda r:(r['settle'],r['stress_over']))),flush=True)
