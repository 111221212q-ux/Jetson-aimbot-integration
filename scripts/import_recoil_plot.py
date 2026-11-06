"""Extract the operator's final-build green-dot recoil plot, without rescaling it.

The supplied crop has approximately10px markers separated by at least8px.
Green-vs-red contrast16 separates its grey body (<=9) from faint dots (>=24);
G>=B retains dim upper dots. Distance maxima with radius>=3 reject edge noise;
a5px neighbourhood separates touching dots. Require the expected point count.
"""
import argparse,hashlib,json
from pathlib import Path
import cv2
import numpy as np

def extract(path,rounds=35,expected=30):
    data=Path(path).read_bytes();im=cv2.imdecode(np.frombuffer(data,np.uint8),1)
    if im is None or im.shape[:2]!=(603,238):raise ValueError('Expected the supplied238x603 plot crop')
    b,g,r=[im[:,:,i].astype(np.int16) for i in range(3)]
    mask=((g-r>=16)&(g>=b)&(g>40)).astype(np.uint8)
    # Explicit plot-panel rectangle excludes the green legend marker below it.
    mask[:24]=0;mask[545:]=0;mask[:,:10]=0;mask[:,229:]=0
    distance=cv2.distanceTransform(mask,cv2.DIST_L2,5)
    maxima=((distance>=3)&(distance>=cv2.dilate(distance,np.ones((5,5),np.uint8))-1e-5)).astype(np.uint8)
    n,labels,stats,centers=cv2.connectedComponentsWithStats(maxima)
    points=sorted([(float(centers[i,0]),float(centers[i,1])) for i in range(1,n)],key=lambda p:-p[1])
    if len(points)!=expected:raise ValueError(f'Expected{expected} dots, extracted{len(points)}; manual review required')
    if rounds<expected:raise ValueError('Requested rounds cannot discard observed dots')
    # The first-shot origin is absent: repeat the first observed increment back
    # to an inferred origin. Added rounds repeat exactly the final increment.
    origin=(2*points[0][0]-points[1][0],2*points[0][1]-points[1][1])
    dx,dy=points[-1][0]-points[-2][0],points[-1][1]-points[-2][1]
    extended=points+[(points[-1][0]+dx*i,points[-1][1]+dy*i) for i in range(1,rounds-expected+1)]
    all_points=[origin]+extended
    increments=[(b[0]-a[0],a[1]-b[1]) for a,b in zip(all_points,all_points[1:])]
    unit=sum(y for x,y in increments)/rounds
    if unit<=0 or any(y<0 for x,y in increments):raise ValueError('Expected an upward cumulative plot')
    patch={'vertical_curve':[y/unit for x,y in increments],'horizontal_curve':[x/unit for x,y in increments],
        'linked_axes':True,'curve_reference':{'vertical_multiplier':.54,'horizontal_multiplier':.54,
        'image_sha256':hashlib.sha256(data).hexdigest(),'observed_points':expected,
        'extended_points':rounds-expected,'origin':'repeat_first_segment','extension':'repeat_last_segment'}}
    return {'weapon_patch':patch,'observed_points':points,'inferred_origin':origin,
        'extended_points':extended[expected:],'image_pixels_per_unit':unit,
        'point_uncertainty_image_px':1,'note':'Image geometry is authoritative; native-screen amplitude remains unmeasured.'}

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('image');p.add_argument('output');args=p.parse_args()
    result=extract(args.image);Path(args.output).write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps({'observed':len(result['observed_points']),'extended':len(result['extended_points']),
        'image_pixels_per_unit':result['image_pixels_per_unit']}))
