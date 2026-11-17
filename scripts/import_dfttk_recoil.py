"""Pin public DFTTK bare-weapon ADS patterns; never infer screen-pixel amplitude."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import urllib.request

SITE='https://dfttk.com'

def fetch(url):
    with urllib.request.urlopen(url,timeout=45) as response:
        return response.read()

def convert(pack,source):
    p=pack.get('payload',pack)
    w=p['weapon'];refs=w['references'];handling=p['handling']
    aiming=handling['aimingProfiles'][refs['aimingProfileId']]
    profile=handling['recoilProfiles'][aiming['adsRecoilProfileId']]
    bullet_id=refs.get('modes',{}).get('sol',{}).get('bulletProfileId')
    speed=p.get('combat',{}).get('bulletProfiles',{}).get(bullet_id,{}).get('initialSpeedCmPerSecond')
    return {'name':p['display']['strings'][p['weaponId']],
            **({'velocity_mps':speed/100} if speed is not None else {}),
            'rpm':60/w['fireControl']['fireIntervalSeconds'],
            'magazine':w['ammunition']['clipCapacity'],
            'fire_modes':w['fireControl']['supportedModes'],
            'pattern':profile,'source':source}

def download():
    raw=fetch(SITE+'/data/v3/manifest.json');manifest=json.loads(raw)
    resource=manifest['resourceBaseUrl'];files=manifest['files']
    def one(item):
        ident,paths=item;path=paths['sharedBuild']['core']
        data=fetch(SITE+resource+'/'+path)
        sha=hashlib.sha256(data).hexdigest()
        expected=files[path]['sha256']
        if sha!=expected:raise ValueError('Source hash mismatch: '+path)
        return ident,convert(json.loads(data),{'path':path,'sha256':sha})
    with ThreadPoolExecutor(max_workers=6) as pool:
        weapons=dict(pool.map(one,manifest['weaponPacks'].items()))
    return {'schema':1,'source':{'site':SITE,'manifest_url':SITE+'/data/v3/manifest.json',
            'manifest_sha256':hashlib.sha256(raw).hexdigest(),
            'data_version':manifest['dataVersion'],'game_build':manifest['gameBuildVersion'],
            'resource_base_url':SITE+resource,
            'units':'DFTTK authored recoil units; native-screen scale unmeasured'},
            'weapons':weapons}

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output',type=Path)
    args=parser.parse_args();result=download()
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({'version':result['source']['data_version'],'weapons':len(result['weapons']),
                      'output':str(args.output)},ensure_ascii=False))
