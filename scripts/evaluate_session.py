#!/usr/bin/env python3
"""Compare local engines on exactly the same saved frames. No USB output.

Unlabeled detection rates are diagnostics, never precision/recall claims.
"""
import argparse
import json
import math
from pathlib import Path
import statistics
import subprocess


def select(boxes, threshold, width, height, fov):
    choices=[]
    for box in boxes:
        if box["conf"] < threshold or box["class"] not in (0,1):
            continue
        dx=box["cx"]-width/2
        offset=50 if box["class"]==1 else 65
        dy=box["cy"]+box["h"]*(0.5-offset/100)-height/2
        distance=math.hypot(dx,dy)
        if distance<fov:
            choices.append((0 if box["class"]==1 else 1,distance,box,dx,dy))
    return min(choices,key=lambda v:v[:2]) if choices else None


def main():
    import cv2
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("session",type=Path)
    parser.add_argument("--engine",action="append",required=True,help="name=/path/to/engine")
    parser.add_argument("--warmup-seconds",type=float,default=10)
    parser.add_argument("--max-samples",type=int,default=120)
    args=parser.parse_args()
    root=Path(__file__).resolve().parent.parent
    records=[json.loads(s) for s in (args.session/"events.detections.jsonl").read_text().splitlines()]
    if not records: raise RuntimeError("No recorded frames")
    start=records[0]["steady_us"]
    samples=[v for v in records if v.get("image") and Path(v["image"]).is_file()
             and v["steady_us"]-start>=args.warmup_seconds*1e6]
    if len(samples)>args.max_samples:
        samples=[samples[round(i*(len(samples)-1)/(args.max_samples-1))] for i in range(args.max_samples)]
    if not samples:raise RuntimeError("No saved samples after warmup")
    output=args.session/"evaluation";output.mkdir(exist_ok=True)
    (output/"samples.json").write_text(json.dumps(samples,indent=2))
    width,height=samples[0]["source_width"],samples[0]["source_height"]
    video=output/"samples.avi"
    writer=cv2.VideoWriter(str(video),cv2.VideoWriter_fourcc(*"MJPG"),30,(width,height))
    if not writer.isOpened():raise RuntimeError("Cannot create shared sample video")
    try:
        for record in samples:
            image=cv2.imread(record["image"])
            if image is None or image.shape[:2]!=(height,width):
                raise RuntimeError("Samples must preserve the full source dimensions")
            writer.write(image)
    finally:writer.release()
    results={"samples":len(samples),"width":width,"height":height,
             "note":"Detection rates on unlabeled samples are not precision or recall", "cases":[]}
    for spec in args.engine:
        name,path=spec.split("=",1)
        if not name.replace("-","").replace("_","").isalnum():raise ValueError("Invalid case name")
        for preprocess in ("letterbox","crop"):
            case=output/(name+"-"+preprocess);case.mkdir(exist_ok=True)
            prefix=case/"events"
            command=[str(root/"bin/aimbot"),"-m",str(Path(path).resolve()),"-c","1,0",
                     "--target-offsets","50,65","--expected-classes","2","--preprocess",preprocess,
                     "--video",str(video.resolve()),"--capture-size",f"{width}x{height}",
                     "-t","0.05","-y","50","-f","50","-x","2000","-k","both","-v","n",
                     "-M","sim","-r","150","--max-frames",str(len(samples)),"--telemetry",str(prefix.resolve())]
            with (case/"run.log").open("w") as log:
                subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=180)
            predictions=[json.loads(s) for s in prefix.with_suffix(".detections.jsonl").read_text().splitlines()]
            if len(predictions)!=len(samples):raise RuntimeError("Prediction/sample count mismatch")
            row={"engine":name,"preprocess":preprocess,"frames":len(predictions),"thresholds":[]}
            for threshold in (0.15,0.25,0.35,0.5):
                has_boxes=has_heads=0
                for frame in predictions:
                    boxes=[b for b in frame["boxes"] if b["conf"]>=threshold]
                    has_boxes+=bool(boxes);has_heads+=any(b["class"]==1 for b in boxes)
                by_fov={}
                for fov in (100,150,200):
                    chosen=[select(p["boxes"],threshold,width,height,fov) for p in predictions]
                    confidences=[v[2]["conf"] for v in chosen if v]
                    by_fov[str(fov)]={"selected_frames":sum(v is not None for v in chosen),
                                      "mean_selected_confidence":statistics.mean(confidences) if confidences else None}
                row["thresholds"].append({"confidence":threshold,"detected_frames":has_boxes,
                                          "head_frames":has_heads,"fov":by_fov})
            results["cases"].append(row)
            (output/"summary.json").write_text(json.dumps(results,indent=2))
            print(json.dumps(row),flush=True)
    print("REPORT",output/"summary.json")


if __name__=="__main__":main()
