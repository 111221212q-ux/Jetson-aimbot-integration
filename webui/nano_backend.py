"""JSON profile console; the running USB gadget is never reconfigured."""
from copy import deepcopy
import hashlib
import json
import os
import re
import socket
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
import models
import recoil
import nano_fan
import camera_probe

GAMES={'delta-force':('三角洲行动','DELTA FORCE'), 'cs2':('反恐精英 2','COUNTER-STRIKE 2'),
       'apex':('APEX 英雄','APEX LEGENDS'),'valorant':('无畏契约','VALORANT')}
UNIT='jetson-aimbot-passthrough.service'
VARIANTS={'delta-force':['delta-force-yolo26-416','delta-force-yolo26-640'],
          'cs2':['cs2-yolo26s-640','cs2-yolo26s-416'],
          'apex':['apex-yolo26m-416','apex-yolo26m-640'],
          'valorant':['valorant-yolo26s-640','valorant-yolo26s-416']}


class Console:
    def __init__(self,root=ROOT):
        self.root=Path(root)
        self.lock=threading.Lock()
        self.cpu_previous=None
        self.last_status=(0,{})
        self.gpu_sample={}
        self._client_cache=None
    def start_telemetry(self):
        if Path('/proc/stat').exists() and shutil.which('tegrastats'):
            threading.Thread(target=self.gpu_worker,daemon=True).start()

    def gpu_worker(self):
        try:
            process=subprocess.Popen(['tegrastats','--interval','2000'],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True)
            for line in process.stdout:
                gpu=re.search(r'GR3D_FREQ (\d+)%',line);temp=re.search(r'gpu@([\d.]+)C',line)
                if gpu:self.gpu_sample['gpu']=int(gpu[1])
                if temp:self.gpu_sample['temperature']=float(temp[1])
        except OSError:pass

    def command(self,args,timeout=12):
        result=subprocess.run(args,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                              text=True,timeout=timeout)
        if result.returncode:raise ValueError((result.stderr or result.stdout or '操作失败')[-2000:])
        return result.stdout

    def path(self,game):
        if game not in GAMES:raise ValueError('未知游戏')
        return self.root/'profiles'/f'{game}.json'

    def profile(self,game):
        return models.read_profile(self.path(game))

    def service(self):
        try:
            raw=self.command(['systemctl','show',UNIT,'-p','ActiveState','-p','MainPID','-p','NRestarts'])
            fields=dict(line.split('=',1) for line in raw.splitlines() if '=' in line)
            pid=int(fields.get('MainPID',0))
            argv=(Path('/proc')/str(pid)/'cmdline').read_bytes().decode().split('\0') if pid else []
            def arg(name,default=''):
                return argv[argv.index(name)+1] if name in argv else default
            engine=arg('-m')
            pc_geometry=None
            pc_desktop=None
            pc_game_code=None
            if arg('--capture-source')=='pc':
                wire=int(arg('--capture-size','640x640').split('x')[0])
                crop=int(arg('--pc-crop-size',str(wire)))
                pc_geometry=[wire,crop]
                desktop_raw=arg('--pc-desktop','2560x1440').split('x')
                if len(desktop_raw)==2:
                    pc_desktop=[int(desktop_raw[0]),int(desktop_raw[1])]
                # The sender follows this code so it never needs a game name.
                try:pc_game_code=int(arg('--pc-game-code','0')) or None
                except ValueError:pc_game_code=None
            game=None
            for key in GAMES:
                try:
                    if Path(engine)==(self.root/self.profile(key)['engine']).resolve():game=key;break
                except (OSError,ValueError,TypeError):pass
            usb_speed=None
            try:
                for udc in Path('/sys/class/udc').glob('*/current_speed'):
                    val=udc.read_text().strip()
                    if val:usb_speed=val;break
            except OSError:pass
            return {'running':fields.get('ActiveState')=='active','pid':pid,'game':game,
                    'assistance':arg('-a','n')=='y','restarts':int(fields.get('NRestarts',0)),
                    'pc_geometry':pc_geometry,'pc_desktop':pc_desktop,'pc_game_code':pc_game_code,
                    'usb_speed':usb_speed}
        except (OSError,ValueError,subprocess.SubprocessError):
            return {'running':False,'pid':0,'game':None,'assistance':False,'restarts':0,
                    'pc_game_code':None}

    def logs(self):
        # Retain about three minutes at the maximum 1Hz fire-status rate so
        # the once-per-minute FPS report remains available between polls.
        # Scope to current boot (-b) so unsynced RTC entries from older boots
        # never shadow live telemetry.
        try:return self.command(['journalctl','-b','-u',UNIT,'-n','180','--no-pager','-o','cat']).splitlines()
        except (OSError,ValueError,subprocess.SubprocessError):return []

    def telemetry(self):
        result={'cpu':None,'gpu':None,'memory':None,'temperature':None}
        try:
            fields=[int(x) for x in Path('/proc/stat').read_text().splitlines()[0].split()[1:8]]
            total,idle=sum(fields),fields[3]+fields[4]
            if self.cpu_previous and total>self.cpu_previous[0]:
                result['cpu']=round(100*(1-(idle-self.cpu_previous[1])/(total-self.cpu_previous[0])),1)
            self.cpu_previous=(total,idle)
            mem={line.split(':')[0]:int(line.split()[1]) for line in Path('/proc/meminfo').read_text().splitlines()}
            result['memory']={'used':round((mem['MemTotal']-mem['MemAvailable'])/1048576,2),
                              'total':round(mem['MemTotal']/1048576,2)}
            temperatures=[]
            for zone in Path('/sys/class/thermal').glob('thermal_zone*'):
                try:temperatures.append(int((zone/'temp').read_text())/1000)
                except (OSError,ValueError,TypeError):pass
            result['temperature']=max(temperatures,default=None)
            for path in (Path('/sys/devices/platform/17000000.ga10b/load'),Path('/sys/devices/17000000.ga10b/load')):
                if path.exists():result['gpu']=round(int(path.read_text())/10,1);break
        except (OSError,ValueError,KeyError,TypeError):pass
        result.update(self.gpu_sample)
        return result

    def camera_state(self):
        return camera_probe.probe_camera(self.command)

    def pc_client_path(self):
        return self.root/'build'/'pc-portable'/'display-link.zip'

    def pc_client_info(self):
        path=self.pc_client_path()
        try:
            stat=path.stat()
            if not path.is_file() or stat.st_size<=0:
                raise OSError('missing')
        except OSError:
            self._client_cache=None
            return {'ready':False,'filename':path.name,'url':'/download/display-link.zip','size_bytes':0,'sha256':''}
        key=(stat.st_mtime_ns,stat.st_size)
        if not self._client_cache or self._client_cache[0]!=key:
            digest=hashlib.sha256()
            with path.open('rb') as stream:
                for chunk in iter(lambda:stream.read(262144),b''):
                    digest.update(chunk)
            self._client_cache=(key,digest.hexdigest())
        return {'ready':True,'filename':path.name,'url':'/download/display-link.zip',
                'size_bytes':stat.st_size,'sha256':self._client_cache[1]}

    def state(self):
        entries=[]
        for key,(name,subtitle) in GAMES.items():
            try:
                p=self.profile(key)
                variants=[]
                for name_id in VARIANTS[key]:
                    try:
                        candidate=models.validate_profile(json.loads((self.root/'profiles'/f'{name_id}.json').read_text(encoding='utf-8')))
                        size,crop,_=models.profile_geometry(candidate)
                        variants.append({'id':name_id,'engine':candidate['engine'],'shape':candidate.get('contract',{}).get('input',{}).get('shape',[]),
                                         'input_size':size,'crop_size':crop})
                    except (OSError,ValueError):pass
                entries.append({'id':key,'name':name,'subtitle':subtitle,'profile':p,'variants':variants,
                                'ready':(self.root/p['engine']).is_file()})
            except (OSError,ValueError):entries.append({'id':key,'name':name,'subtitle':subtitle,'profile':None,'ready':False})
        log=self.logs()
        starts=[index for index,line in enumerate(log) if 'AI 线程已启动' in line]
        fps_lines=log[starts[-1]+1:] if starts else log
        fps=[int(value) for line in fps_lines for value in re.findall(r'\[AI FPS\] (\d+)',line)]
        identity=Path('/sys/kernel/config/usb_gadget/l4t')
        current={}
        try:current={'idVendor':(identity/'idVendor').read_text().strip(),
                     'idProduct':(identity/'idProduct').read_text().strip()}
        except OSError:pass
        backup=self.root/'build/usb-identity/original.json'
        changed=False
        if current and backup.is_file():
            try:
                original=json.loads(backup.read_text())
                changed=any(current.get(field)!=original.get(field) for field in ('idVendor','idProduct'))
            except (OSError,ValueError):pass
        service=self.service();fire_status=None;pipeline=None
        for line in reversed(log):
            if '[PIPELINE] ' not in line:continue
            try:
                value=json.loads(line.split('[PIPELINE] ',1)[1])
                if service['running'] and value.get('pid')==service['pid']:pipeline=value;break
            except (ValueError,TypeError):pass
        for line in reversed(log):
            if '[AUTO_FIRE] ' not in line:continue
            try:
                value=json.loads(line.split('[AUTO_FIRE] ',1)[1])
                if service['running'] and value.get('pid')==service['pid']:fire_status=value;break
            except (ValueError,TypeError):pass
        recoil_status=None
        for line in reversed(log):
            if '[RECOIL] ' not in line:continue
            try:
                value=json.loads(line.split('[RECOIL] ',1)[1])
                if service['running'] and value.get('pid')==service['pid']:recoil_status=value;break
            except (ValueError,TypeError):pass
        return {'games':entries,'service':service,'auto_fire':fire_status,'recoil_status':recoil_status,
                'recoil_baselines':recoil.recoil_library.metadata(),
                'apex_recoil_baselines':recoil.recoil_library.metadata('apex'),
                'pipeline':pipeline,'telemetry':self.telemetry(),'fan':nano_fan.fan_state(self.command),
                'camera':self.camera_state(),
                'pc_client':self.pc_client_info(),
                'fps':fps[-1] if fps else None,'logs':log,
                'mouse':{'id':(f"{current['idVendor']}:{current['idProduct']}" if current else None),
                         'identity_changed':changed,
                         'detail':(f"USB 设备身份 {current['idVendor']}:{current['idProduct']}。鼠标是复合设备上的 HID 接口，报告格式与接入的物理鼠标一致。" if current else '未读到 USB 设备身份。')}}

    def save(self,game,changes):
        p=deepcopy(self.profile(game))
        previous_labels=set(p['labels'])
        previous_source=p.get('capture',{}).get('source','camera')
        previous_delay=p['delay_ms']
        previous_control=deepcopy(p.get('control',{}))
        previous_speed=list(p.get('speed',[100,100]))
        previous_ads_speed=list(p.get('ads_speed',[100,100]))
        switching=False;candidate=None
        allowed={'confidence','fov','delay_ms','speed','ads_speed','aim_key','control','targets','preprocess','model_variant','tracking','auto_fire','capture','recoil'}
        if game=='delta-force':allowed.add('auto_flash')
        if game=='valorant':allowed.add('human_motion')
        if not isinstance(changes,dict) or set(changes)-allowed:raise ValueError('配置包含不可修改字段')
        next_source=changes.get('capture',{}).get('source',previous_source) if isinstance(changes.get('capture'),dict) else previous_source
        source_switched=next_source in ('camera','pc','obs') and next_source!=previous_source
        source_tuning=deepcopy(p.get('source_tuning') or {})
        tuning_keys=('delay_ms','control','speed','ads_speed')
        track_source_tuning=source_switched or 'source_tuning' in p or any(k in changes for k in tuning_keys)
        if track_source_tuning:
            source_tuning[previous_source]={'delay_ms':previous_delay,'control':deepcopy(previous_control),
                                            'speed':list(previous_speed),'ads_speed':list(previous_ads_speed)}
        if source_switched:
            target_slot=source_tuning.get(next_source)
            if isinstance(target_slot,dict):
                if 'delay_ms' not in changes and 'delay_ms' in target_slot:
                    p['delay_ms']=target_slot['delay_ms']
                if 'control' in target_slot:
                    p['control']=deepcopy(target_slot['control'])
                if 'speed' not in changes and 'speed' in target_slot:
                    p['speed']=list(target_slot['speed'])
                if 'ads_speed' not in changes and 'ads_speed' in target_slot:
                    p['ads_speed']=list(target_slot['ads_speed'])
        if 'model_variant' in changes:
            variant=changes['model_variant']
            if variant not in VARIANTS[game]:raise ValueError('不允许跨游戏选择模型')
            candidate=models.validate_profile(json.loads((self.root/'profiles'/f'{variant}.json').read_text(encoding='utf-8')))
            switching=p['engine']!=candidate['engine']
            p['engine']=candidate['engine'];p['contract']=candidate['contract']
            p['name']=candidate['name']
            p['labels']=candidate['labels']
            p['output_format']=candidate.get('output_format','raw')
            p['model_source']=candidate.get('model_source',{'description':candidate['name']})
        for key,value in changes.items():
            if key=='recoil':p[key]=recoil.merge(p.get(key),value)
            elif key=='capture':
                if not isinstance(value,dict) or set(value)-{'source','pc','camera_mode','obs'}:raise ValueError('采集设置包含不可修改字段')
                if 'pc' in value and not isinstance(value['pc'],dict):raise ValueError('电脑采集参数必须是对象')
                if 'obs' in value and not isinstance(value['obs'],dict):raise ValueError('OBS 采集参数必须是对象')
                p['capture']={**p['capture'],**{k:v for k,v in value.items() if k not in ('pc','camera_mode','obs')},
                              'pc':{**p['capture'].get('pc',{}),**value.get('pc',{}),'game':game}}
                if 'obs' in value or 'obs' in p['capture']:
                    p['capture']['obs']={**p['capture'].get('obs',{}),**value.get('obs',{})}
            elif key in ('control','auto_fire','auto_flash','human_motion','tracking') and isinstance(value,dict):p[key]={**p.get(key,{}),**value}
            elif key!='model_variant':p[key]=value
        if candidate is not None:
            size,crop,_=models.profile_geometry(candidate)
            current_pc=p['capture'].get('pc',{})
            requested_pc=changes.get('capture',{}).get('pc',{})
            if 'crop_size' in requested_pc:crop=requested_pc['crop_size']
            elif p['capture'].get('source')=='pc' and current_pc.get('input_size',640)==size:
                crop=current_pc.get('crop_size',crop)
            p['capture']['pc']={**p['capture'].get('pc',{}),'input_size':size,'crop_size':crop}
            if size==416 and p['capture'].get('source')=='pc':
                p['preprocess']='crop'
        requested_camera_mode=changes.get('capture',{}).get('camera_mode') if isinstance(changes.get('capture'),dict) else None
        if requested_camera_mode is not None:
            pc=p['capture'].get('pc',{})
            if p['capture'].get('source')=='camera' and pc.get('crop_size')==1280 and 'crop_size' not in changes['capture'].get('pc',{}):pc['crop_size']=640
            cam=self.camera_state()
            if not cam.get('ready'):raise ValueError('未检测到 USB 采集卡，请确认采集卡已接入 Nano 的 USB 口')
            chosen=camera_probe.find_mode(cam.get('modes'),cam.get('device'),requested_camera_mode)
            if not chosen:raise ValueError('当前采集卡不支持所选采集模式')
            p['capture']={**p['capture'],**chosen,'cuda_graph':p['capture'].get('cuda_graph',True)}
        elif changes.get('capture',{}).get('source')=='camera':
            pc=p['capture'].get('pc',{})
            if pc.get('crop_size')==1280 and 'crop_size' not in changes['capture'].get('pc',{}):pc['crop_size']=640
            cam=self.camera_state()
            if cam.get('ready') and cam.get('selected'):
                p['capture']={**p['capture'],**cam['selected'],'cuda_graph':p['capture'].get('cuda_graph',True)}
        if p['capture'].get('source')=='pc':
            pc=p['capture'].get('pc',{})
            requested_pc=changes.get('capture',{}).get('pc',{})
            dw,dh=pc.get('desktop_width',2560),pc.get('desktop_height',1440)
            if isinstance(dw,int) and isinstance(dh,int) and min(dw,dh)<pc.get('crop_size',640) and 'crop_size' not in requested_pc:
                pc['crop_size']=pc.get('input_size',640)
        if switching:
            if game=='apex':
                aliases={'enemy':'body','body':'enemy'}
                p['targets']=[{**t,'label':aliases[t['label']]}
                    if t['label'] not in p['labels'] and aliases.get(t['label']) in p['labels'] else t
                    for t in p['targets']]
            p['targets']=[t for t in p['targets'] if t['label'] in p['labels']]
            if not p['targets']:p['targets']=deepcopy(candidate['targets'])
            if game=='valorant' and 'head' not in previous_labels and 'head' in p['labels']:
                heads=[t for t in candidate['targets'] if t['label']=='head']
                if not any(t['label']=='head' for t in p['targets']):p['targets']=deepcopy(heads)+p['targets']
            for target in candidate['targets']:
                if target.get('ads_only') and not any(t['label']==target['label'] for t in p['targets']):
                    p['targets'].append(deepcopy(target))
        active_source=p.get('capture',{}).get('source','camera')
        if track_source_tuning:
            source_tuning[active_source]={'delay_ms':p['delay_ms'],'control':deepcopy(p.get('control',{})),
                                          'speed':list(p['speed']),'ads_speed':list(p['ads_speed'])}
            p['source_tuning']=source_tuning
        models.validate_profile(p,game)
        if len(p['targets'])>len(p['labels']):raise ValueError('目标类别不合法')
        for target in p['targets']:
            if set(target)-{'label','y_percent','y_pixels','y_pixels_min_height','ads_only'}:raise ValueError('目标字段不合法')
        owner=self.path(game).parent.stat()
        for path,value in ((self.path(game).with_suffix('.json.bak'),self.profile(game)),(self.path(game),p)):
            models.atomic_json(path,value)
            if hasattr(os,'chown'):os.chown(path,owner.st_uid,owner.st_gid)
        return p

    def stop(self):
        if self.command(['systemctl','show',UNIT,'-p','LoadState','--value']).strip()!='not-found':
            self.command(['systemctl','stop',UNIT])

    def launch(self,game,assistance):
        p=self.profile(game)
        if not (self.root/p['engine']).is_file():raise ValueError('模型还未准备完成')
        self.command(['/usr/bin/python3',str(self.root/'scripts/models.py'),'check',game],timeout=30)
        self.stop()
        args=['systemd-run','--unit='+UNIT.removesuffix('.service'),'--collect','--property=Type=exec',
              '--property=Restart=always','--property=RestartSec=1','--working-directory='+str(self.root),
              '/usr/bin/stdbuf','-oL','-eL','/usr/bin/python3',str(self.root/'scripts/models.py'),
              'run',game,'--mode','hidg']
        if not assistance:args.append('--passthrough')
        self.command(args)
        time.sleep(1)
        if not self.service()['running']:raise ValueError('启动失败，请查看运行日志')

    def action(self,request):
        if not self.lock.acquire(blocking=False):raise ValueError('另一项操作正在进行')
        try:
            action=request.get('action');game=request.get('game')
            if action=='fan_profile':
                mode=request.get('mode')
                if mode not in nano_fan.MODES or mode not in nano_fan.available_profiles():
                    raise ValueError('设备没有此风扇模式')
                try:
                    self.command([sys.executable,str(Path(nano_fan.__file__).resolve()),mode],timeout=22)
                except (OSError,subprocess.SubprocessError) as error:
                    raise ValueError('风扇服务响应失败，请查看设备状态') from error
                fan=nano_fan.fan_state(self.command)
                if fan['profile']!=mode:raise ValueError('温控服务未确认风扇模式')
                return {'ok':True,'fan':fan}
            if action=='recoil_seed':
                if game not in ('delta-force','apex'):raise ValueError('此游戏没有内置武器库')
                p=self.profile(game)
                calibration=p.get('calibration',{})
                if game=='apex':
                    px=calibration.get('ads',{}).get('source_px_per_count',(1,1))
                    seeded=recoil.recoil_library.seed_apex(p.get('recoil'),px)
                else:
                    px=calibration.get('source_px_per_count',(.5163333333333333,.5245))
                    seeded=recoil.recoil_library.seed(p.get('recoil') or recoil.defaults(),px)
                return {'profile':self.save(game,{'recoil':seeded})}
            if action=='recoil_fit':
                self.profile(game)
                return {'recoil':recoil.fit(request.get('recoil'),request.get('measurement'))}
            if action=='recoil_curve_defaults':
                self.path(game)
                rounds=request.get('magazine')
                if type(rounds) is not int or not 1<=rounds<=500:
                    raise ValueError('弹匣发数需为1～500的整数')
                weapon={'magazine':rounds}
                baseline=request.get('baseline_id')
                if baseline is not None:
                    if recoil.recoil_library.baseline_game(baseline)!=game:raise ValueError('武器基准与游戏不匹配')
                    weapon['baseline_id']=baseline
                return {'curves':{axis:recoil.weights(weapon,axis) for axis in ('vertical','horizontal')}}
            if action=='capture_mode':
                mode=request.get('mode')
                if mode not in ('camera','pc'):raise ValueError('不支持的画面来源模式')
                camera_mode=request.get('camera_mode')
                cam=self.camera_state() if mode=='camera' else None
                if mode=='camera' and not cam.get('ready'):
                    raise ValueError('未检测到 USB 采集卡，请确认采集卡已接入 Nano 的 USB 口')
                if mode=='camera' and camera_mode is not None:
                    if not camera_probe.find_mode(cam.get('modes'),cam.get('device'),camera_mode):
                        raise ValueError('当前采集卡不支持所选采集模式')
                old=self.service()
                saved=[]
                for key in GAMES:
                    if not self.path(key).is_file():continue
                    previous=self.profile(key)
                    capture_change={'source':mode}
                    if mode=='camera' and camera_mode is not None:
                        capture_change['camera_mode']=camera_mode
                    if mode=='pc' and previous.get('preprocess')!='crop':
                        self.save(key,{'capture':capture_change,'preprocess':'crop'})
                    else:
                        self.save(key,{'capture':capture_change})
                    saved.append((key,previous))
                if old.get('running') and old.get('game'):
                    try:self.launch(old['game'],old['assistance'])
                    except Exception:
                        for key,previous in saved:
                            path=self.path(key);models.atomic_json(path,previous)
                            if hasattr(os,'chown'):
                                owner=path.parent.stat();os.chown(path,owner.st_uid,owner.st_gid)
                        try:self.launch(old['game'],old['assistance'])
                        except Exception:pass
                        raise
                return {'ok':True,'mode':mode,'games':[k for k,_ in saved],'camera':cam}
            if action=='save':return {'profile':self.save(game,request.get('changes'))}
            if action in ('apply','switch','start'):
                old=self.service()
                previous=self.profile(game) if action=='apply' else None
                assistance=request.get('assistance',old.get('assistance',False))
                if type(assistance) is not bool:raise ValueError('辅助开关必须是布尔值')
                if action=='apply':self.save(game,request.get('changes'))
                try:self.launch(game,assistance)
                except Exception:
                    if previous is not None:
                        path=self.path(game);models.atomic_json(path,previous)
                        if hasattr(os,'chown'):
                            owner=path.parent.stat();os.chown(path,owner.st_uid,owner.st_gid)
                    if old.get('running') and old.get('game'):
                        try:self.launch(old['game'],old['assistance'])
                        except Exception:pass
                    raise
            elif action=='poweroff':
                if request.get('confirm') is not True:raise ValueError('请先确认关闭 Nano')
                # Give the HTTP acknowledgement time to reach the browser.
                self.command(['/usr/bin/systemd-run','--unit=jetson-nano-console-poweroff',
                              '--on-active=3s','--timer-property=AccuracySec=100ms',
                              '/usr/bin/systemctl','--no-block','poweroff'])
            elif action=='stop':self.stop()
            elif action=='assistance':
                value=request.get('enabled')
                if type(value) is not bool:raise ValueError('辅助开关必须是布尔值')
                service=self.service()
                if not service['running']:raise ValueError('请先启动服务')
                with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:sock.sendto(f'aim={int(value)}'.encode(),('127.0.0.1',47700))
                # Persist it through a mode restart; process argv remains authoritative.
                self.launch(service['game'],value)
            else:raise ValueError('未知操作')
            return {'ok':True}
        finally:self.lock.release()
