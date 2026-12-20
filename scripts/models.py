#!/usr/bin/env python3
"""Validate, replace and launch model profiles on the Jetson.

Profiles use label names so replacing a model with a different label order does
not silently select the wrong class. No command invokes USB setup or sudo.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT/'scripts'))
import recoil
from pc_geometry import profile_geometry

TRACKING_LEAD_FIELDS=('lead_body_ms','lead_head_ms','lead_max_ms')
DEFAULT_BURST_WAIT_MS=300
DEFAULT_CS2_BURST_WAIT_MS=400
DEFAULT_CROUCH_LEAD_MS=80
DEFAULT_SPRAY_BODY_SHOTS=4
DEFAULT_SPRAY_BODY_Y_PERCENT=50
DEFAULT_SPRAY_PERIOD_MS=100.0
SPRAY_BODY_LABELS=('body','enemy','ct_body','t_body')
SPRAY_HEAD_LABELS=('head','ct_head','t_head')
CONTROL_SCALE_MAX = 3
CONTROL_SCALES = (
    ("response_scale", "response", 1),
    ("integral_cap_scale", "i-cap", 1),
    ("feedforward_scale", "ff-scale", 1),
    ("p_scale", "p-scale", None),
    ("i_scale", "i-scale", None),
    ("d_scale", "d-scale", None),
)

def profile_path(name):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
        raise ValueError("Profile names use letters, numbers, hyphens and underscores")
    return ROOT / "profiles" / (name + ".json")


def number(value, low, high, field):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f"{field} must be between {low} and {high}")


def validate_control(control, prefix="control."):
    if not isinstance(control, dict):
        raise ValueError(f"{prefix[:-1]} must be an object")
    if type(control.get('micro_enabled', False)) is not bool:
        raise ValueError('微辅助开关必须是布尔值')
    strength = control.get('micro_strength', 50)
    if type(strength) is not int or not 0 <= strength <= 100:
        raise ValueError('微辅助力度必须是 0～100 的整数')
    for key, _, _ in CONTROL_SCALES:
        for field in (key, "hip_" + key):
            if field in control:
                number(control[field], 0, CONTROL_SCALE_MAX, prefix + field)
                if key == "response_scale" and control[field] == 0:
                    raise ValueError(f"{prefix}{field} must be positive")


def validate_profile(p,game=None):
    if p.get("schema") != 1:
        raise ValueError("Unsupported profile schema")
    if 'recoil' in p:
        recoil.validate(p['recoil'])
        if game in ('apex','delta-force','cs2','valorant'):
            for weapon in p['recoil']['weapons'].values():
                ident=weapon.get('baseline_id')
                if ident is not None and recoil.recoil_library.baseline_game(ident)!=game:
                    raise ValueError('武器基准与游戏不匹配')
    labels = p.get("labels")
    if not isinstance(labels, list) or not labels or any(not isinstance(v, str) or not v for v in labels) or len(set(labels)) != len(labels):
        raise ValueError("labels must be a nonempty ordered list of unique names")
    if not isinstance(p.get("engine"), str) or not p["engine"]:
        raise ValueError("engine path is required")
    if p.get('output_format','raw') not in ('raw','end2end'):
        raise ValueError('output_format must be raw or end2end')
    tracking=p.get('tracking',{})
    if not isinstance(tracking,dict):raise ValueError('tracking must be an object')
    for flag in ('fast_association','middle_hip_toggle','spray_body_enabled'):
        if type(tracking.get(flag,False)) is not bool:raise ValueError('tracking.'+flag+' must be boolean')
    spray_shots=tracking.get('spray_body_shots',DEFAULT_SPRAY_BODY_SHOTS)
    if type(spray_shots) is not int or not 1<=spray_shots<=100:
        raise ValueError('扫射切身体枪数必须是 1～100 的整数')
    number(tracking.get('spray_body_y_percent',DEFAULT_SPRAY_BODY_Y_PERCENT),0,100,'tracking.spray_body_y_percent')
    for field in TRACKING_LEAD_FIELDS:
        number(tracking.get(field,0),0,1000,'tracking.'+field)
    fire=p.get('auto_fire',{})
    if not isinstance(fire,dict) or set(fire)-{'enabled','observe_only','allow_ai','hip_enabled','min_confidence','inset','body_scale','confirm_frames','burst_wait_ms','crouch_before_fire','crouch_lead_ms'}:
        raise ValueError('Invalid auto_fire fields')
    for key,default in (('enabled',False),('observe_only',True),('allow_ai',False),('hip_enabled',True),('crouch_before_fire',False)):
        if type(fire.get(key,default)) is not bool:raise ValueError('auto_fire.'+key+' must be boolean')
    number(fire.get('min_confidence',.7),0,1,'auto_fire.min_confidence')
    number(fire.get('inset',.1),-1,.45,'auto_fire.inset')
    number(fire.get('body_scale',1),.1,4,'auto_fire.body_scale')
    if type(fire.get('confirm_frames',2)) is not int or not 1<=fire.get('confirm_frames',2)<=10:
        raise ValueError('auto_fire.confirm_frames must be an integer in [1,10]')
    burst_wait=fire.get('burst_wait_ms',DEFAULT_BURST_WAIT_MS)
    if type(burst_wait) is not int or not 0<=burst_wait<=5000:
        raise ValueError('点射回落等待必须是 0～5000 毫秒的整数')
    crouch_lead=fire.get('crouch_lead_ms',DEFAULT_CROUCH_LEAD_MS)
    if type(crouch_lead) is not int or not 0<=crouch_lead<=500:
        raise ValueError('开火前下蹲提前必须是 0～500 毫秒的整数')
    if fire.get('enabled',False) and p.get('aim_key','both')=='fire':
        raise ValueError('自动开火需要瞄准触发按键包含右键')
    flash=p.get('auto_flash',{})
    if not isinstance(flash,dict) or set(flash)-{'enabled','min_height_px','confirm_frames'}:
        raise ValueError('自动爆闪配置字段不合法')
    if type(flash.get('enabled',False)) is not bool:
        raise ValueError('自动爆闪开关必须是布尔值')
    if type(flash.get('min_height_px',150)) is not int or not 1<=flash.get('min_height_px',150)<=2160:
        raise ValueError('自动爆闪高度必须是 1～2160 的整数')
    if type(flash.get('confirm_frames',2)) is not int or not 1<=flash.get('confirm_frames',2)<=10:
        raise ValueError('自动爆闪连续确认帧数必须是 1～10 的整数')
    human=p.get('human_motion',{})
    if not isinstance(human,dict) or set(human)-{'enabled'}:
        raise ValueError('人类操作特征配置字段不合法')
    if type(human.get('enabled',False)) is not bool:
        raise ValueError('人类操作特征开关必须是布尔值')
    targets = p.get("targets")
    if not isinstance(targets, list) or not targets:
        raise ValueError("At least one target label is required")
    seen = set()
    for target in targets:
        if target.get("label") not in labels or target["label"] in seen:
            raise ValueError("Target labels must exist exactly once in labels")
        seen.add(target["label"])
        if type(target.get('ads_only',False)) is not bool:raise ValueError('target.ads_only must be boolean')
        number(target.get("y_percent"), 0, 100, "target.y_percent")
        number(target.get("y_pixels",0), -1080, 1080, "target.y_pixels")
        number(target.get("y_pixels_min_height",0), 0, 1080, "target.y_pixels_min_height")
        height=target.get("min_height_px",0)
        if type(height) is not int or not 0<=height<=2160:
            raise ValueError("最小追踪像素高度必须是 0～2160 的整数")
    if tracking.get('spray_body_enabled',False) and not any(t['label'] in SPRAY_BODY_LABELS for t in targets):
        raise ValueError('扫射切身体中心模式需要目标列表中包含身体类别')
    if p.get("preprocess") not in ("letterbox", "crop"):
        raise ValueError("preprocess must be letterbox or crop")
    if p.get("aim_key","both") not in ("fire","ads","both","any"):
        raise ValueError("aim_key must be fire, ads, both or any")
    number(p.get("confidence"), 0, 1, "confidence")
    number(p.get("fov"), 10, 2000, "fov")
    number(p.get("delay_ms"), 0, 120, "delay_ms")
    validate_control(p.get("control", {}))
    source_tuning = p.get("source_tuning")
    if source_tuning is not None:
        if not isinstance(source_tuning, dict) or set(source_tuning) - {"camera", "pc", "obs"}:
            raise ValueError("source_tuning only supports camera, pc and obs slots")
        for slot_name, slot in source_tuning.items():
            if not isinstance(slot, dict) or set(slot) - {"delay_ms", "control", "speed", "ads_speed"}:
                raise ValueError(f"source_tuning.{slot_name} only supports delay_ms, control, speed and ads_speed")
            if "delay_ms" in slot:
                number(slot["delay_ms"], 0, 120, f"source_tuning.{slot_name}.delay_ms")
            if "control" in slot:
                validate_control(slot["control"], f"source_tuning.{slot_name}.control.")
            for speed_key in ("speed", "ads_speed"):
                if speed_key in slot:
                    pair = slot[speed_key]
                    if not isinstance(pair, list) or len(pair) != 2:
                        raise ValueError(f"source_tuning.{slot_name}.{speed_key} requires two integers")
                    for v in pair:
                        number(v, 1, 10000, f"source_tuning.{slot_name}.{speed_key}")
                        if type(v) is not int:
                            raise ValueError(f"source_tuning.{slot_name}.{speed_key} requires integers")
    for key in ("speed", "ads_speed"):
        if not isinstance(p.get(key), list) or len(p[key]) != 2:
            raise ValueError(f"{key} requires two integers")
        for v in p[key]:
            number(v, 1, 10000, key)
            if type(v) is not int:
                raise ValueError(f"{key} requires integers")
    capture = p.get("capture", {})
    if capture.get('source','camera') not in ('camera','pc','obs'):raise ValueError('capture.source must be camera, pc or obs')
    obs=capture.get('obs',{})
    if not isinstance(obs,dict) or set(obs)-{'port','codec','fps','cuda_graph'}:
        raise ValueError('Invalid capture.obs fields')
    for key,default,low,high in (('port',18805,1024,65535),('fps',120,1,240)):
        value=obs.get(key,default)
        if type(value) is not int:raise ValueError('capture.obs.'+key+' must be integer')
        number(value,low,high,'capture.obs.'+key)
    if obs.get('codec','h264') not in ('h264','h265'):raise ValueError('capture.obs.codec must be h264 or h265')
    if type(obs.get('cuda_graph',True)) is not bool:raise ValueError('capture.obs.cuda_graph must be boolean')
    pc=capture.get('pc',{})
    if not isinstance(pc,dict) or set(pc)-{'port','desktop_width','desktop_height','max_frame_age_ms','nominal_fps','cuda_graph','game','input_size','crop_size'}:
        raise ValueError('Invalid capture.pc fields')
    for key,default,low,high in (('port',18804,1024,65535),('desktop_width',2560,640,16384),
                               ('desktop_height',1440,640,16384),('nominal_fps',120,1,240)):
        value=pc.get(key,default)
        if type(value) is not int:raise ValueError('capture.pc.'+key+' must be integer')
        number(value,low,high,'capture.pc.'+key)
    number(pc.get('max_frame_age_ms',40),1,200,'capture.pc.max_frame_age_ms')
    if type(pc.get('cuda_graph',True)) is not bool:raise ValueError('capture.pc.cuda_graph must be boolean')
    if 'game' in pc and pc['game'] not in ('delta-force','cs2','apex','valorant'):raise ValueError('Invalid PC game')
    size,crop_size,_=profile_geometry(p)
    if capture.get('source')=='pc':
        if min(pc.get('desktop_width',2560),pc.get('desktop_height',1440))<crop_size:raise ValueError('电脑桌面小于采集裁剪范围')
        if p.get('preprocess')!='crop' or p.get('contract',{}).get('input',{}).get('shape')!=[1,3,size,size]:
            raise ValueError('电脑输入尺寸必须匹配模型和中心裁剪模式')
        if pc.get('desktop_width',2560)*capture.get('height',1080)!=pc.get('desktop_height',1440)*capture.get('width',1920):
            raise ValueError('电脑与已标定采集画面的宽高比必须一致')
    if type(capture.get("mjpeg_roi",False)) is not bool:raise ValueError("capture.mjpeg_roi must be boolean")
    if type(capture.get("cuda_graph",True)) is not bool:raise ValueError("capture.cuda_graph must be boolean")
    if capture.get("format") not in ("NV12", "MJPG", "YUY2") or not re.fullmatch(r"/dev/video[0-9]+", capture.get("device", "")):
        raise ValueError("Capture must name /dev/videoN and a supported format")
    number(capture.get("fps"), 1, 240, "capture.fps")
    if type(capture["fps"]) is not int:
        raise ValueError("capture.fps requires an integer")
    for key,default in (("width",1920),("height",1080)):
        value=capture.get(key,default)
        if type(value) is not int or value<=0:
            raise ValueError(f"capture.{key} must be a positive integer")
    if capture.get('source','camera')=='camera':
        shape=p.get('contract',{}).get('input',{}).get('shape')
        if isinstance(shape,list) and len(shape)==4 and all(isinstance(v,int) for v in shape[2:]):
            if shape[2]>capture.get('height',1080) or shape[3]>capture.get('width',1920):
                raise ValueError('采集卡分辨率小于模型输入尺寸')
    return p


def read_profile(path):
    p=json.loads(path.read_text(encoding='utf-8'))
    validate_profile(p,path.stem)
    if path.stem=='apex':
        px=p.get('calibration',{}).get('ads',{}).get('source_px_per_count',(1,1))
        p['recoil']=recoil.recoil_library.seed_apex(p.get('recoil'),px,recoil.MAX_WEAPONS)
        validate_profile(p,path.stem)
    return p


def load_profile(name):
    return read_profile(profile_path(name))


def engine_path(p):
    path = Path(p["engine"])
    return path if path.is_absolute() else ROOT / path


def apex_lead_ratio(settings):
    weapon=settings['weapons'][settings['active_weapon']]
    library=recoil.recoil_library.library('apex')['weapons']
    baseline=library.get(weapon.get('baseline_id'),{}).get('ballistics',{})
    velocity=weapon.get('ballistics',{}).get('velocity_mps',0)
    if velocity<100:velocity=baseline.get('velocity_mps',0)
    if not velocity:return 1
    # The saved time is calibrated at Flatline speed. At equal range, flight
    # time in the constant-speed approximation is inversely proportional to muzzle speed.
    return library['apex-flatline']['ballistics']['velocity_mps']/velocity


def inspect_engine(path, labels, output_format='raw'):
    import tensorrt as trt

    data = path.read_bytes()
    trt.init_libnvinfer_plugins(trt.Logger(trt.Logger.ERROR), "")
    with trt.Runtime(trt.Logger(trt.Logger.ERROR)) as runtime:
        engine = runtime.deserialize_cuda_engine(data)
        if engine is None:
            raise ValueError("Cannot deserialize engine. Export ONNX and build the engine on this Nano")
        inputs, outputs = [], []
        for i in range(engine.num_io_tensors):
            name = engine.get_tensor_name(i)
            info = {"name": name, "shape": list(engine.get_tensor_shape(name)), "dtype": str(engine.get_tensor_dtype(name))}
            if engine.get_tensor_dtype(name) not in (trt.float32, trt.float16):
                raise ValueError("Only FP32/FP16 I/O tensors are supported")
            (inputs if engine.get_tensor_mode(name) == trt.TensorIOMode.INPUT else outputs).append(info)
        if len(inputs) != 1 or len(outputs) != 1:
            raise ValueError("Exactly one input and one output required")
        shape = inputs[0]["shape"]
        if len(shape) != 4 or shape[:2] != [1, 3] or any(v <= 0 for v in shape) or max(shape[2:]) > 1080:
            raise ValueError("Expected static [1,3,H,W], spatial dimensions <=1080")
        out = outputs[0]["shape"]
        if len(out) != 3 or out[0] != 1 or any(v <= 0 for v in out):
            raise ValueError("Expected raw YOLOv8/11 output [1,4+classes,boxes] or its transpose")
        validate_output_shape(out,labels,output_format)
        info={"sha256": hashlib.sha256(data).hexdigest(), "tensorrt": trt.__version__, "input": inputs[0], "output": outputs[0]}
        if output_format=='end2end':info['output_format']=output_format
        return info


def validate_output_shape(out,labels,output_format='raw'):
    if output_format=='end2end':
        if out!=[1,300,6]:raise ValueError('End-to-end requires [1,300,6]')
    elif output_format=='raw':
        if len(out)!=3 or out[0]!=1:raise ValueError('Expected batch-one raw YOLO output')
        attrs,boxes=sorted(out[1:])
        if attrs!=4+len(labels) or boxes<=attrs:
            raise ValueError(f'Output {out} does not match {len(labels)} raw labels')
    else:raise ValueError('Unknown model output format')


def check(p):
    info = inspect_engine(engine_path(p), p["labels"],p.get('output_format','raw'))
    if "contract" in p and p["contract"] != info:
        raise ValueError("Engine differs from recorded contract; use replace to validate it")
    return info


def atomic_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def launch_command(p, args):
    capture = p["capture"]
    pc_input=capture.get('source','camera')=='pc'
    obs_input=capture.get('source','camera')=='obs'
    pc=capture.get('pc',{})
    obs=capture.get('obs',{})
    size,crop_size,_=profile_geometry(p)
    shape=p.get('contract',{}).get('input',{}).get('shape')
    obs_side=shape[2] if (isinstance(shape,list) and len(shape)==4 and type(shape[2]) is int and shape[2]==shape[3] and shape[2]>0) else size
    recoil_data=recoil.runtime(p.get('recoil'))
    profile_name=getattr(args,'profile','')
    delta_profile=profile_name=='delta-force' or profile_name.startswith('delta-force-')
    apex_profile=profile_name=='apex' or profile_name.startswith('apex-')
    valorant_profile=profile_name=='valorant' or profile_name.startswith('valorant-')
    cs2_profile=profile_name=='cs2' or profile_name.startswith('cs2-')
    targets=p["targets"]
    faction_ids=None
    faction_labels=('ct_head','ct_body','t_head','t_body')
    if args.mode=='hidg' and cs2_profile and targets[0]['label'] in faction_labels and all(
            label in p['labels'] for label in faction_labels):
        faction_ids=[p['labels'].index(label) for label in faction_labels]
        initial=targets[0]['label'].split('_',1)[0]
        opposite='ct' if initial=='t' else 't'
        if not any(t['label'] in faction_labels and t['label'].startswith(opposite+'_') for t in targets):
            targets=targets+[{**t,'label':opposite+'_'+t['label'].split('_',1)[1]}
                             for t in targets if t['label'] in faction_labels]
    fps=pc.get('nominal_fps',120) if pc_input else (obs.get('fps',120) if obs_input else capture['fps'])
    max_v="3000" if (not pc_input and not obs_input and args.mode=="hidg" and (valorant_profile or cs2_profile)) else "2000"
    command = [str(ROOT / "bin" / "aimbot"), "-m", str(engine_path(p)),
               "-c", ",".join(str(p["labels"].index(t["label"])) for t in targets),
               "--target-offsets", ",".join(str(t["y_percent"]) for t in targets),
               "--expected-classes", str(len(p["labels"])), "--preprocess", p["preprocess"],
               "-t", str(p["confidence"]), "-y", str(p["targets"][0]["y_percent"]),
               "-d", capture["device"], "-f", str(fps), "--capture-format", capture["format"],
               "-r", str(p["fov"]), "-l", str(p["delay_ms"]), "-x", max_v, "-k", p.get("aim_key","both"),
               "--spd", ",".join(map(str, p["speed"])), "--ads-spd", ",".join(map(str, p["ads_speed"])),
               "-v", "y" if args.preview else "n", "-a", "n" if args.passthrough else "y", "-M", args.mode,
               "--max-frames", str(args.max_frames)]
    if args.mode=="hidg" and profile_name=="delta-force":
        # Delta Force uses twice the nominal command ceiling.
        command += ["--aim-output-limit","4000"]
    command += ["--capture-size", f'{size}x{size}' if pc_input else (f'{obs_side}x{obs_side}' if obs_input else f"{capture.get('width',1920)}x{capture.get('height',1080)}")]
    if faction_ids is not None:command+=['--cs2-factions',' '.join(map(str,faction_ids))]
    direction_game=next((game for game,active in (('delta-force',delta_profile),('apex',apex_profile),
                                                  ('valorant',valorant_profile),('cs2',cs2_profile)) if active),None)
    if args.mode=='hidg' and direction_game:
        direction_labels={'head','body','enemy',*faction_labels}
        if cs2_profile and faction_ids is None:
            direction_labels&={t['label'] for t in targets}
        ids=[str(i) for i,label in enumerate(p['labels']) if label in direction_labels]
        if ids:command+=['--direction-alert',direction_game,','.join(ids)]
    if recoil_data:
        if args.mode!='hidg' and not(args.mode=='sim' and p['recoil'].get('observe_only',True)):
            raise ValueError('压枪需要HIDG输出；SIM仅支持观察模式')
        command+=['--recoil-data',recoil_data]
        if args.mode=='hidg' and valorant_profile:
            command+=['--recoil-hip-fire']
    secondary_fire=False
    if args.mode=='hidg' and (delta_profile or apex_profile) and p.get('recoil'):
        if delta_profile:command+=['--recoil-hip-fire']
        settings=p['recoil'];slots=settings.get('slots',{});weapons=settings['weapons']
        secondary=slots.get('2') if delta_profile else None
        ids=(settings['active_weapon'],slots.get('1') if secondary else None,secondary)
        shared=settings.get('shared_drop') if delta_profile else None
        ballistics=[recoil.ballistics_runtime(weapons.get(ident,{}),shared) for ident in ids]
        snipers=[weapons.get(ident,{}) for ident in ids]
        for slot,weapon in enumerate(snipers):
            if delta_profile and recoil.sniper_card(weapon):
                wait=weapon.get('ballistics',{}).get('ads_ms',recoil.DEFAULT_SNIPER_ADS_MS)
                command+=['--sniper-ads-slot'+str(slot),str(wait)]
        secondary_fire=bool(secondary)
        if secondary_fire:
            for slot,weapon in enumerate(ids[1:],1):
                if weapon is not None:
                    command+=['--recoil-slot'+str(slot),recoil.runtime(settings,weapon) or 'off']
            command.append('--secondary-auto-fire')
        if any(ballistics):
            body=next((label for label in (('body','enemy') if apex_profile else ('body',)) if label in p['labels']),None)
            if body is None:raise ValueError('下坠补偿需要带敌人身体类别的模型')
            command+=['--ballistics-body-class',str(p['labels'].index(body))]
            if 'head' in p['labels']:command+=['--ballistics-head-class',str(p['labels'].index('head'))]
            for slot,payload in enumerate(ballistics):
                if payload:command+=['--ballistics-slot'+str(slot),payload]
    if pc_input:
        game=pc.get('game')
        if game is None:
            name=getattr(args,'profile','')
            game=next((item for item in ('delta-force','cs2','apex','valorant') if name==item or name.startswith(item+'-')),None)
        if game is None:raise ValueError('PC input requires its game identity')
        scale=pc.get('desktop_height',1440)/capture.get('height',1080)
        command+=['--pc-crop-size',str(crop_size),'--capture-source','pc','--pc-port',str(pc.get('port',18804)),
                  '--pc-desktop',f"{pc.get('desktop_width',2560)}x{pc.get('desktop_height',1440)}",
                  '--pc-game-code',str({'delta-force':1,'cs2':2,'apex':3,'valorant':4}[game]),
                  '--pc-max-age',str(pc.get('max_frame_age_ms',40)),
                  '--pc-coordinate-scale',str(scale)]
        if pc.get('cuda_graph',True):command.append('--cuda-graph')
        if game=='delta-force' and size==416 and crop_size==932:
            reticle_engine=ROOT/'engine'/'red-dot-932-to-416.engine'
            if reticle_engine.is_file():
                # Confidence selected by train_reticle_keypoint.py on validation frames.
                command+=['--reticle-engine',str(reticle_engine),'0.69']
    if obs_input:
        command+=['--capture-source','obs','--obs-port',str(obs.get('port',18805)),
                  '--obs-codec',obs.get('codec','h264'),'--obs-crop-size',str(obs_side)]
        if obs.get('cuda_graph',True):command.append('--cuda-graph')
    if any(target.get('y_pixels',0) for target in targets):
        command += ['--target-y-pixels',','.join(str(target.get('y_pixels',0)) for target in targets)]
    if any(target.get('y_pixels_min_height',0) for target in targets):
        command += ['--target-y-min-height',','.join(str(target.get('y_pixels_min_height',0)) for target in targets)]
    heights=[target.get('min_height_px',0) for target in targets]
    if any(heights):
        command += ['--target-min-height',','.join(map(str,heights))]
    if not pc_input and not obs_input and capture.get("cuda_graph",True):
        command.append("--cuda-graph")
    if not pc_input and not obs_input and capture["format"]=="MJPG" and (capture.get("mjpeg_roi",False) or getattr(args,"mjpeg_roi",False)):
        command.append("--mjpeg-roi")
    tracking=p.get('tracking',{})
    if tracking.get('fast_association',False):command.append('--fast-association')
    if (args.mode=='hidg' and delta_profile and pc_input and size==416 and tracking.get('fast_association',False)
            and 'body' in p['labels'] and any(t['label']=='head' for t in targets)):
        command+=['--head-gap-support',str(p['labels'].index('head')),str(p['labels'].index('body'))]
    if args.mode=='hidg':
        bodies=[i for i,label in enumerate(p['labels']) if label in ('body','enemy','ct_body','t_body')]
        heads=[i for i,label in enumerate(p['labels']) if label in ('head','ct_head','t_head')]
        body,other_body=(bodies+[-1,-1])[:2]
        head,other_head=(heads+[-1,-1])[:2]
        body_ms=tracking.get('lead_body_ms',0) if body>=0 else 0
        head_ms=tracking.get('lead_head_ms',0) if head>=0 else 0
        max_ms=tracking.get('lead_max_ms',0)
        if apex_profile and p.get('recoil') and max_ms>0 and (body_ms>0 or head_ms>0):
            ratio=apex_lead_ratio(p['recoil'])
            body_ms=format(min(1000,body_ms*ratio),'.12g')
            head_ms=format(min(1000,head_ms*ratio),'.12g')
        if body>=0 or head>=0:
            classes=f'{body} {head}'
            if other_body>=0 or other_head>=0:classes+=f' {other_body} {other_head}'
            command+=['--tracking-lead',f'{body_ms} {head_ms} {max_ms} {classes}']
    middle_toggle=args.mode=='hidg' and tracking.get('middle_hip_toggle',False)
    if middle_toggle:command.append('--middle-hip-toggle')
    if args.mode=='hidg' and valorant_profile and tracking.get('spray_body_enabled',False):
        selected_labels={t['label'] for t in targets}
        spray_bodies=[str(i) for i,label in enumerate(p['labels']) if label in SPRAY_BODY_LABELS and label in selected_labels]
        if not spray_bodies:
            raise ValueError('扫射切身体中心模式需要目标列表中包含身体类别')
        spray_heads=[str(i) for i,label in enumerate(p['labels']) if label in SPRAY_HEAD_LABELS and label in selected_labels]
        recoil_cfg=p.get('recoil') or {}
        weapon=(recoil_cfg.get('weapons') or {}).get(recoil_cfg.get('active_weapon') or '',{})
        rpm=weapon.get('rpm')
        period_ms=60000.0/rpm if isinstance(rpm,(int,float)) and not isinstance(rpm,bool) and rpm>0 else DEFAULT_SPRAY_PERIOD_MS
        shots=tracking.get('spray_body_shots',DEFAULT_SPRAY_BODY_SHOTS)
        y_pct=tracking.get('spray_body_y_percent',DEFAULT_SPRAY_BODY_Y_PERCENT)
        command+=['--spray-body',f'{shots} {format(y_pct,".6g")} {format(period_ms,".6g")}',
                  '--spray-body-classes',','.join(spray_bodies)]
        if spray_heads:command+=['--spray-head-classes',','.join(spray_heads)]
    if args.mode=='hidg' and valorant_profile and p.get('human_motion',{}).get('enabled',False):
        command.append('--human-motion')
    flash=p.get('auto_flash',{})
    flash_enabled=args.mode=='hidg' and delta_profile and flash.get('enabled',False)
    if flash_enabled:command+=['--auto-flash-height',str(flash.get('min_height_px',150)),
                              '--auto-flash-frames',str(flash.get('confirm_frames',2))]
    fire=p.get('auto_fire',{})
    fire_enabled=fire.get('enabled',False)
    if fire_enabled or secondary_fire:
        if args.mode!='hidg' and not(args.mode=='sim' and fire.get('observe_only',True)):
            raise ValueError('Auto fire requires HIDG, or SIM observe mode')
        if fire_enabled:command.append('--auto-fire')
        command+=['--auto-fire-mode','observe' if fire.get('observe_only',True) else 'live',
                  '--auto-fire-confidence',str(fire.get('min_confidence',.7)),
                  '--auto-fire-inset',str(fire.get('inset',.1)),
                  '--auto-fire-body-scale',str(fire.get('body_scale',1)),
                  '--auto-fire-frames',str(fire.get('confirm_frames',2))]
        if not fire.get('hip_enabled',True):command.append('--auto-fire-no-hip')
        if valorant_profile and args.mode=='hidg':
            recoil_settings=p.get('recoil',{})
            weapon=recoil_settings.get('weapons',{}).get(recoil_settings.get('active_weapon'),{})
            # Use one click per 100 ms until a weapon card supplies its cadence.
            interval=math.ceil(60000/weapon.get('rpm',600))
            command+=['--auto-fire-burst',f'{interval} {fire.get("burst_wait_ms",DEFAULT_BURST_WAIT_MS)}']
        elif cs2_profile and args.mode=='hidg':
            # The shared 600 RPM fallback gives a 100 ms interval without a weapon card.
            wait=fire.get('burst_wait_ms',DEFAULT_CS2_BURST_WAIT_MS)
            command+=['--auto-fire-burst',f'100 {wait} 1 2']
        if (valorant_profile or cs2_profile) and args.mode=='hidg' and fire.get('crouch_before_fire',False):
            command+=['--auto-fire-crouch',str(fire.get('crouch_lead_ms',DEFAULT_CROUCH_LEAD_MS))]
    if fire_enabled or secondary_fire or middle_toggle or flash_enabled:
        selected={t['label'] for t in targets}
        faction_targets={'ct_head','ct_body','t_head','t_body'}
        enemies=[str(index) for index,label in enumerate(p['labels'])
                 if label in ('head','body','enemy') or (label in faction_targets and label in selected)]
        if enemies:command+=['--auto-fire-classes',','.join(enemies)]
    if fire_enabled or secondary_fire:
        bodies=[index for index,label in enumerate(p['labels'])
                if label in ('body','enemy') or (label in ('ct_body','t_body') and label in selected)]
        if bodies:command+=['--auto-fire-body-class',str(bodies[0])]
        if 'ai' in p['labels']:command+=['--auto-fire-ai-class',str(p['labels'].index('ai'))]
        if fire.get('allow_ai',False):command.append('--auto-fire-allow-ai')
    command += ['--output-format',p.get('output_format','raw')]
    ads_classes=[str(p['labels'].index(t['label'])) for t in targets if t.get('ads_only',False)]
    if ads_classes:command += ['--ads-classes',','.join(ads_classes)]
    control=p.get("control",{})
    if control.get('micro_enabled',False):command+=['--aim-strength',str(control.get('micro_strength',50))]
    for key,flag,default in CONTROL_SCALES:
        if key in control or default is not None:
            command += ["--"+flag,str(control.get(key,default))]
        if "hip_"+key in control:
            command += ["--hip-"+flag,str(control["hip_"+key])]
    if args.telemetry:
        command += ["--telemetry",str(Path(args.telemetry).resolve())]
    if args.mode=="hidg" and profile_name:
        try:
            prof_file=profile_path(profile_name)
            if prof_file.is_file():command += ["--calib-profile",str(prof_file)]
        except ValueError:pass
    if args.collect:
        command += ["-o",str(Path(args.collect).resolve()),"-e","auto","-A",str(1/args.sample_hz),
                    "-C",str(round(1000/args.sample_hz)),"-q","95"]
    if args.video:
        if args.mode != "sim":
            raise ValueError("Video input requires simulation mode")
        command += ["--video", str(Path(args.video).resolve())]
    if args.mouse and args.mouse != "auto":
        command += ["-D", args.mouse]
    return command


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("list")
    for action in ("check", "run", "replace", "rollback"):
        command = sub.add_parser(action)
        command.add_argument("profile")
        if action == "replace":
            command.add_argument("--engine", type=Path, required=True)
            command.add_argument("--labels", help="Comma-separated label names in exact model order; retain current order if omitted")
            command.add_argument('--output-format',choices=('raw','end2end'))
        if action == "run":
            command.add_argument("--mode", choices=("sim", "hidg"), default="sim")
            command.add_argument("--video")
            command.add_argument("--max-frames", type=int, default=0)
            command.add_argument("--preview", action="store_true")
            command.add_argument("--mjpeg-roi",action="store_true",help="Native-pixel MJPEG ROI decode; preview/collection/offline retain full frames")
            command.add_argument("--passthrough", action="store_true", help="Pass physical input through with auxiliary motion disabled")
            command.add_argument("--mouse", help="Default/auto: all relative mice with hotplug; otherwise a fixed by-id keyword or evdev path")
            command.add_argument("--telemetry", help="Local JSONL/CSV output prefix")
            command.add_argument("--collect", help="Local directory for timestamped sample frames")
            command.add_argument("--sample-hz", type=float, default=2, help="Approximate frame collection cadence")
    args = parser.parse_args()
    try:
        if args.action == "list":
            for path in sorted((ROOT / "profiles").glob("*.json")):
                p = load_profile(path.stem)
                print(f"{path.stem}: {p['name']} | {p['engine']} | {','.join(p['labels'])}")
            return 0
        path = profile_path(args.profile)
        p = load_profile(args.profile)
        if args.action == "rollback":
            old = validate_profile(json.loads(path.with_suffix(".json.bak").read_text(encoding="utf-8")))
            check(old)
            atomic_json(path, old)
            print("Rolled back:", args.profile)
            return 0
        if args.action == "replace":
            if args.output_format:p['output_format']=args.output_format
            if args.labels:
                p["labels"] = [v.strip() for v in args.labels.split(",")]
            validate_profile(p)
            info = inspect_engine(args.engine.resolve(), p["labels"],p.get('output_format','raw'))
            destination = ROOT / "engine" / f"{args.profile}-{info['sha256'][:16]}.engine"
            destination.parent.mkdir(exist_ok=True)
            if args.engine.resolve() != destination:
                fd, tmp = tempfile.mkstemp(dir=destination.parent, suffix=".engine")
                os.close(fd)
                try:
                    shutil.copyfile(args.engine, tmp)
                    if hashlib.sha256(Path(tmp).read_bytes()).hexdigest() != info["sha256"]:
                        raise ValueError("Source engine changed while copying")
                    os.replace(tmp, destination)
                finally:
                    if os.path.exists(tmp):
                        os.unlink(tmp)
            p["engine"] = str(destination.relative_to(ROOT))
            p["contract"] = info
            atomic_json(path.with_suffix(".json.bak"), load_profile(args.profile))
            atomic_json(path, p)
            print(json.dumps(info, ensure_ascii=False, indent=2))
            return 0
        info = check(p)
        if args.action == "check":
            print(json.dumps(info, ensure_ascii=False, indent=2))
            return 0
        if args.max_frames < 0:
            raise ValueError("max-frames must be nonnegative")
        number(args.sample_hz,0.1,10,"sample-hz")
        if args.telemetry:
            Path(args.telemetry).resolve().parent.mkdir(parents=True,exist_ok=True)
        command = launch_command(p, args)
        print("Profile:", args.profile, "| mode:", args.mode, flush=True)
        os.execv(command[0], command)
    except (ValueError, OSError, KeyError, TypeError, ImportError) as exc:
        print("ERROR:", exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
