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


def profile_path(name):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
        raise ValueError("Profile names use letters, numbers, hyphens and underscores")
    return ROOT / "profiles" / (name + ".json")


def number(value, low, high, field):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f"{field} must be between {low} and {high}")


def validate_profile(p):
    if p.get("schema") != 1:
        raise ValueError("Unsupported profile schema")
    if 'recoil' in p:recoil.validate(p['recoil'])
    labels = p.get("labels")
    if not isinstance(labels, list) or not labels or any(not isinstance(v, str) or not v for v in labels) or len(set(labels)) != len(labels):
        raise ValueError("labels must be a nonempty ordered list of unique names")
    if not isinstance(p.get("engine"), str) or not p["engine"]:
        raise ValueError("engine path is required")
    if p.get('output_format','raw') not in ('raw','end2end'):
        raise ValueError('output_format must be raw or end2end')
    tracking=p.get('tracking',{})
    if not isinstance(tracking,dict):raise ValueError('tracking must be an object')
    for flag in ('fast_association','middle_hip_toggle'):
        if type(tracking.get(flag,False)) is not bool:raise ValueError('tracking.'+flag+' must be boolean')
    fire=p.get('auto_fire',{})
    if not isinstance(fire,dict) or set(fire)-{'enabled','observe_only','allow_ai','hip_enabled','min_confidence','inset','body_scale','confirm_frames'}:
        raise ValueError('Invalid auto_fire fields')
    for key,default in (('enabled',False),('observe_only',True),('allow_ai',False),('hip_enabled',True)):
        if type(fire.get(key,default)) is not bool:raise ValueError('auto_fire.'+key+' must be boolean')
    number(fire.get('min_confidence',.7),0,1,'auto_fire.min_confidence')
    number(fire.get('inset',.1),-1,.45,'auto_fire.inset')
    number(fire.get('body_scale',1),.1,4,'auto_fire.body_scale')
    if type(fire.get('confirm_frames',2)) is not int or not 1<=fire.get('confirm_frames',2)<=10:
        raise ValueError('auto_fire.confirm_frames must be an integer in [1,10]')
    if fire.get('enabled',False) and p.get('aim_key','both')=='fire':
        raise ValueError('自动开火需要瞄准触发按键包含右键')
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
    if p.get("preprocess") not in ("letterbox", "crop"):
        raise ValueError("preprocess must be letterbox or crop")
    if p.get("aim_key","both") not in ("fire","ads","both","any"):
        raise ValueError("aim_key must be fire, ads, both or any")
    number(p.get("confidence"), 0, 1, "confidence")
    number(p.get("fov"), 10, 1000, "fov")
    number(p.get("delay_ms"), 0, 120, "delay_ms")
    control=p.get("control",{})
    if not isinstance(control,dict):raise ValueError("control must be an object")
    if type(control.get('micro_enabled',False)) is not bool:
        raise ValueError('微辅助开关必须是布尔值')
    strength=control.get('micro_strength',50)
    if type(strength) is not int or not 0<=strength<=100:
        raise ValueError('微辅助力度必须是 0～100 的整数')
    number(control.get("response_scale",1),0,1,"control.response_scale")
    if control.get("response_scale",1)==0:raise ValueError("response_scale must be positive")
    number(control.get("integral_cap_scale",1),0,1,"control.integral_cap_scale")
    number(control.get("feedforward_scale",1),0,1,"control.feedforward_scale")
    for key in ('hip_response_scale','hip_integral_cap_scale','hip_feedforward_scale'):
        if key in control:
            number(control[key],0,1,'control.'+key)
            if key=='hip_response_scale' and control[key]==0:raise ValueError('Hip response must be positive')
    for key in ("speed", "ads_speed"):
        if not isinstance(p.get(key), list) or len(p[key]) != 2:
            raise ValueError(f"{key} requires two integers")
        for v in p[key]:
            number(v, 1, 10000, key)
            if type(v) is not int:
                raise ValueError(f"{key} requires integers")
    capture = p.get("capture", {})
    if capture.get('source','camera') not in ('camera','pc'):raise ValueError('capture.source must be camera or pc')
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
    if (size,crop_size)!=(640,640) and capture.get('source')!='pc':raise ValueError('该采集模式需要电脑抓屏')
    if min(pc.get('desktop_width',2560),pc.get('desktop_height',1440))<crop_size:raise ValueError('电脑桌面小于采集裁剪范围')
    if capture.get('source')=='pc':
        if p.get('preprocess')!='crop' or p.get('contract',{}).get('input',{}).get('shape')!=[1,3,size,size]:
            raise ValueError('电脑输入尺寸必须匹配模型和中心裁剪模式')
        if pc.get('desktop_width',2560)*capture.get('height',1080)!=pc.get('desktop_height',1440)*capture.get('width',1920):
            raise ValueError('电脑与已标定采集画面的宽高比必须一致')
    if type(capture.get("mjpeg_roi",False)) is not bool:raise ValueError("capture.mjpeg_roi must be boolean")
    if capture.get("format") not in ("NV12", "MJPG", "YUY2") or not re.fullmatch(r"/dev/video[0-9]+", capture.get("device", "")):
        raise ValueError("Capture must name /dev/videoN and a supported format")
    number(capture.get("fps"), 1, 240, "capture.fps")
    if type(capture["fps"]) is not int:
        raise ValueError("capture.fps requires an integer")
    for key,default in (("width",1920),("height",1080)):
        value=capture.get(key,default)
        if type(value) is not int or value<=0:
            raise ValueError(f"capture.{key} must be a positive integer")
    return p


def load_profile(name):
    return validate_profile(json.loads(profile_path(name).read_text(encoding="utf-8")))


def engine_path(p):
    path = Path(p["engine"])
    return path if path.is_absolute() else ROOT / path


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
    pc=capture.get('pc',{})
    size,crop_size,_=profile_geometry(p)
    recoil_data=recoil.runtime(p.get('recoil'))
    fps=pc.get('nominal_fps',120) if pc_input else capture['fps']
    command = [str(ROOT / "bin" / "aimbot"), "-m", str(engine_path(p)),
               "-c", ",".join(str(p["labels"].index(t["label"])) for t in p["targets"]),
               "--target-offsets", ",".join(str(t["y_percent"]) for t in p["targets"]),
               "--expected-classes", str(len(p["labels"])), "--preprocess", p["preprocess"],
               "-t", str(p["confidence"]), "-y", str(p["targets"][0]["y_percent"]),
               "-d", capture["device"], "-f", str(fps), "--capture-format", capture["format"],
               "-r", str(p["fov"]), "-l", str(p["delay_ms"]), "-x", "2000", "-k", p.get("aim_key","both"),
               "--spd", ",".join(map(str, p["speed"])), "--ads-spd", ",".join(map(str, p["ads_speed"])),
               "-v", "y" if args.preview else "n", "-a", "n" if args.passthrough else "y", "-M", args.mode,
               "--max-frames", str(args.max_frames)]
    command += ["--capture-size", f'{size}x{size}' if pc_input else f"{capture.get('width',1920)}x{capture.get('height',1080)}"]
    if recoil_data:
        if args.mode!='hidg' and not(args.mode=='sim' and p['recoil'].get('observe_only',True)):
            raise ValueError('压枪需要HIDG输出；SIM仅支持观察模式')
        command+=['--recoil-data',recoil_data]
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
    if any(target.get('y_pixels',0) for target in p['targets']):
        command += ['--target-y-pixels',','.join(str(target.get('y_pixels',0)) for target in p['targets'])]
    if any(target.get('y_pixels_min_height',0) for target in p['targets']):
        command += ['--target-y-min-height',','.join(str(target.get('y_pixels_min_height',0)) for target in p['targets'])]
    if not pc_input and (capture.get("mjpeg_roi",False) or getattr(args,"mjpeg_roi",False)):command.append("--mjpeg-roi")
    tracking=p.get('tracking',{})
    if tracking.get('fast_association',False):command.append('--fast-association')
    middle_toggle=args.mode=='hidg' and tracking.get('middle_hip_toggle',False)
    if middle_toggle:command.append('--middle-hip-toggle')
    fire=p.get('auto_fire',{})
    if fire.get('enabled',False):
        if args.mode!='hidg' and not(args.mode=='sim' and fire.get('observe_only',True)):
            raise ValueError('Auto fire requires HIDG, or SIM observe mode')
        command+=['--auto-fire','--auto-fire-mode','observe' if fire.get('observe_only',True) else 'live',
                  '--auto-fire-confidence',str(fire.get('min_confidence',.7)),
                  '--auto-fire-inset',str(fire.get('inset',.1)),
                  '--auto-fire-body-scale',str(fire.get('body_scale',1)),
                  '--auto-fire-frames',str(fire.get('confirm_frames',2))]
        if not fire.get('hip_enabled',True):command.append('--auto-fire-no-hip')
    if fire.get('enabled',False) or middle_toggle:
        selected={t['label'] for t in p['targets']}
        faction_targets={'ct_head','ct_body','t_head','t_body'}
        enemies=[str(index) for index,label in enumerate(p['labels'])
                 if label in ('head','body','enemy') or (label in faction_targets and label in selected)]
        if enemies:command+=['--auto-fire-classes',','.join(enemies)]
    if fire.get('enabled',False):
        bodies=[index for index,label in enumerate(p['labels'])
                if label in ('body','enemy') or (label in ('ct_body','t_body') and label in selected)]
        if bodies:command+=['--auto-fire-body-class',str(bodies[0])]
        if 'ai' in p['labels']:command+=['--auto-fire-ai-class',str(p['labels'].index('ai'))]
        if fire.get('allow_ai',False):command.append('--auto-fire-allow-ai')
    command += ['--output-format',p.get('output_format','raw')]
    ads_classes=[str(p['labels'].index(t['label'])) for t in p['targets'] if t.get('ads_only',False)]
    if ads_classes:command += ['--ads-classes',','.join(ads_classes)]
    control=p.get("control",{})
    if control.get('micro_enabled',False):command+=['--aim-strength',str(control.get('micro_strength',50))]
    command += ["--response",str(control.get("response_scale",1)),
                "--i-cap",str(control.get("integral_cap_scale",1)),
                "--ff-scale",str(control.get("feedforward_scale",1))]
    for key,flag in (('hip_response_scale','--hip-response'),('hip_integral_cap_scale','--hip-i-cap'),('hip_feedforward_scale','--hip-ff-scale')):
        if key in control:command += [flag,str(control[key])]
    if args.telemetry:
        command += ["--telemetry",str(Path(args.telemetry).resolve())]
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
