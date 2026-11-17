"""Offline bare-weapon patterns in authored units, independent of mouse calibration."""
from copy import deepcopy
from functools import lru_cache
import json
import math
from pathlib import Path

DATA=Path(__file__).resolve().parents[1]/'data/recoil/delta-force.json'

@lru_cache(maxsize=2)
def library(game='delta-force'):
    path=DATA.with_name('apex.json') if game=='apex' else DATA
    data=json.loads(path.read_text(encoding='utf-8'))
    if data.get('schema')!=1 or not data.get('weapons'):
        raise ValueError('裸枪曲线库格式不正确')
    return data

def baseline_game(ident):
    return 'apex' if isinstance(ident,str) and ident.startswith('apex-') else 'delta-force'

def baseline(ident):
    weapons=library(baseline_game(ident))['weapons']
    if not isinstance(ident,str) or ident not in weapons:
        raise ValueError('未找到对应的裸枪曲线')
    return weapons[ident]

def increments(pattern,rounds,single=False):
    """Match the source calculator's shared initial length and vertical-first loop."""
    continuous=pattern.get('continuousFire',{})
    has_continuous=bool(continuous.get('horizontalValues') or continuous.get('verticalValues'))
    if single and pattern.get('singleShot'):
        first=pattern['singleShot']
    elif has_continuous:
        first=continuous
    else:
        first={**pattern.get('singleShot',{})}
        for axis in ('horizontal','vertical'):
            first[axis+'Values']=first.get(axis+'Values',[])[:1]
    loop=pattern.get('loop',{})
    initial=max(len(first.get('horizontalValues',[])),len(first.get('verticalValues',[])))
    cycle=len(loop.get('verticalValues',[])) or len(loop.get('horizontalValues',[])) or 1
    result=[]
    for shot in range(rounds):
        values=[]
        for axis in ('horizontal','vertical'):
            raw=first.get(axis+'Values',[])
            tail=loop.get(axis+'Values',[])
            source,index=(first,shot) if shot<initial or not tail else (loop,(shot-initial)%cycle)
            raw=source.get(axis+'Values',[])
            value=(raw[index] if index<len(raw) else raw[-1] if raw else 0)
            value*=source.get(axis+'Scale',1) or 1
            if not isinstance(value,(int,float)) or not math.isfinite(value):
                raise ValueError('裸枪曲线包含非有限数值')
            values.append(value)
        result.append(tuple(values))
    return result

@lru_cache(maxsize=128)
def unit(ident):
    b=baseline(ident)
    single=b['fire_modes']==['Single']
    regular=increments(b['pattern'],b['magazine'],single)
    # Fixed per-weapon normalizer: changing magazine capacity cannot alter amplitude.
    # Mean vertical increment gives familiar per-shot pixel amplitude. The 1/10
    # bound retains the existing editable-weight range for every tail sample.
    all_points=increments(b['pattern'],500,single)
    magnitude=max(abs(v) for pair in all_points for v in pair)
    scale=max(sum(abs(y) for x,y in regular)/len(regular),magnitude/10)
    # Zero-only source placeholders remain zero. Identity normalization does not
    # turn an unavailable pattern into a calibrated model.
    return scale if scale>0 else 1

@lru_cache(maxsize=512)
def curves(ident,rounds):
    b=baseline(ident)
    points=increments(b['pattern'],rounds,b['fire_modes']==['Single'])
    scale=unit(ident)
    return tuple(x/scale for x,y in points),tuple(y/scale for x,y in points)

@lru_cache(maxsize=2)
def metadata(game='delta-force'):
    data=library(game)
    return {'source':deepcopy(data['source']), 'weapons':{
        ident:{'name':b['name'],'rpm':b['rpm'],'magazine':b['magazine'],
               'fire_modes':b['fire_modes'],
               **({'ballistics':deepcopy(b['ballistics'])} if 'ballistics' in b else {}),
               **({'velocity_mps':b['velocity_mps']} if 'velocity_mps' in b else {}),
               **({'burst':deepcopy(b['burst'])} if 'burst' in b else {}),
               'available':any(x or y for x,y in increments(b['pattern'],500,b['fire_modes']==['Single']))}
        for ident,b in data['weapons'].items()}}

def card(ident,px):
    b=baseline(ident)
    result=dict(name=b['name'],rpm=b['rpm'],magazine=b['magazine'],
        vertical_multiplier=1,horizontal_multiplier=1,stability_multiplier=1,
        base_vertical_px=0,base_horizontal_px=0,px_per_count_x=px[0],px_per_count_y=px[1],
        gain_x=1,gain_y=1,vertical_curve=[],horizontal_curve=[],tests=[],
        baseline_id=ident,linked_axes=True,
        curve_reference={'vertical_multiplier':1,'horizontal_multiplier':1})
    if 'ballistics' in b:
        data=b['ballistics']
        result['ballistics']=dict(enabled=False,velocity_mps=data['velocity_mps'],zero_m=data['zero_m'] or 0,
                                  distance_m=0,body_px=0,vfov_deg=0,
                                  scale=1 if data['gravity_scale'] is None else data['gravity_scale'])
    return result

def seed_apex(current,px,limit=None):
    weapons=library('apex')['weapons']
    result=deepcopy(current) if current else dict(enabled=False,observe_only=True,
        active_weapon=next(iter(weapons)),weapons={})
    saved=result['weapons']
    known={w.get('baseline_id') for w in saved.values()}
    for ident in weapons:
        if limit is not None and len(saved)>=limit:break
        if ident in known or ident in saved:continue
        saved[ident]=card(ident,px)
    return result

def seed(current,px):
    """Add missing cards, preserving configured curves, tests, selection and switches."""
    result=deepcopy(current)
    weapons=result['weapons']
    thompson=weapons.get('thompson')
    if thompson and not thompson.get('baseline_id') and not thompson.get('curve_reference') and not thompson.get('vertical_curve') and not thompson.get('horizontal_curve') and not thompson.get('tests') and not thompson['base_vertical_px'] and not thompson['base_horizontal_px']:
        thompson.update(baseline_id='18020000046',linked_axes=True,
                        curve_reference={'vertical_multiplier':1,'horizontal_multiplier':1})
    known={w.get('baseline_id') for w in weapons.values()}
    for ident in library()['weapons']:
        if ident not in known:
            key='df-'+ident
            if key in weapons:raise ValueError('裸枪预设标识与自定义武器冲突：'+key)
            weapons[key]=card(ident,px)
    return result
