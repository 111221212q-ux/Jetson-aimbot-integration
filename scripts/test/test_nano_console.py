import importlib.util
import json
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'webui'))
from nano_backend import Console
from nano_server import handler
from http.server import ThreadingHTTPServer


class ConsoleTests(unittest.TestCase):
    def test_apex_presets_seed_and_route_only_the_selected_weapon(self):
        from types import SimpleNamespace
        import models
        initial=json.loads((ROOT/'profiles/apex.json').read_text(encoding='utf-8'))
        initial.pop('recoil',None)
        (self.root/'profiles/apex.json').write_text(json.dumps(initial),encoding='utf-8')
        profile=self.console.profile('apex')
        config=profile['recoil']
        self.assertEqual(len(config['weapons']),31)
        self.assertEqual(config['active_weapon'],'apex-r-301')
        args=SimpleNamespace(profile='apex',mode='hidg',preview=False,passthrough=False,
                             max_frames=0,telemetry=None,collect=None,video=None,mouse=None)
        self.assertNotIn('--ballistics-slot0',models.launch_command(profile,args))
        request={'action':'recoil_curve_defaults','game':'apex','baseline_id':'apex-volt','magazine':28}
        curve=self.console.action(request)['curves']['vertical']
        self.assertAlmostEqual(curve[27],curve[15])
        self.assertLess(min(curve),0)
        with self.assertRaises(ValueError):self.console.action({**request,'game':'delta-force'})
        weapon=config['weapons']['apex-r-301']
        config['enabled']=True
        weapon.update(base_vertical_px=3,vertical_curve=[-1]+[1]*(weapon['magazine']-1))
        weapon['ballistics'].update(enabled=True,distance_m=100,vfov_deg=30)
        profile=self.console.save('apex',{'recoil':config})
        for labels in (['body','teammate'],['teammate','enemy','head']):
            with self.subTest(labels=labels):
                profile['labels']=labels
                profile['targets']=[{'label':labels[0 if labels[0]=='body' else 1],'y_percent':50}]
                argv=models.launch_command(profile,args)
                self.assertEqual(argv[argv.index('--ballistics-body-class')+1],str(0 if labels[0]=='body' else 1))
                self.assertEqual(argv[argv.index('--ballistics-slot0')+1],'737 50 100 0 30 1.3')
                self.assertIn('--recoil-data',argv)
                self.assertNotIn('--sniper-ads-slot0',argv)
        self.assertEqual(self.console.action({'action':'recoil_seed','game':'apex'})['profile']['recoil'],config)

    def test_apex_weapon_speed_scales_lead_and_preserves_an_older_profile(self):
        from types import SimpleNamespace
        import models
        import recoil
        path=self.root/'profiles/apex.json'
        old=json.loads((ROOT/'profiles/apex.json').read_text(encoding='utf-8'))
        saved=recoil.recoil_library.card('apex-flatline',(.6,.7))
        saved['ballistics']['velocity_mps']=600
        old['recoil']={'enabled':False,'observe_only':True,'active_weapon':'my-flatline',
                       'weapons':{'my-flatline':saved}}
        old['tracking']={'lead_body_ms':104,'lead_max_ms':300}
        path.write_text(json.dumps(old),encoding='utf-8')
        original=path.read_bytes()
        profile=self.console.profile('apex')
        self.assertEqual(profile['recoil']['weapons']['my-flatline'],saved)
        self.assertEqual(len(profile['recoil']['weapons']),31)
        self.assertEqual(path.read_bytes(),original)
        args=SimpleNamespace(profile='apex',mode='hidg',preview=False,passthrough=False,
                             max_frames=0,telemetry=None,collect=None,video=None,mouse=None)
        for ident,velocity in (('my-flatline',600),('apex-r-301',737),('apex-bocek-compound-bow',254)):
            with self.subTest(weapon=ident):
                profile['recoil']['active_weapon']=ident
                argv=models.launch_command(profile,args)
                lead=argv[argv.index('--tracking-lead')+1].split()
                self.assertAlmostEqual(float(lead[0]),104*610/velocity)
                self.assertEqual(lead[1:],['0','300','0','-1'])
                self.assertNotIn('--ballistics-slot0',argv)

    def test_recoil_curve_defaults_use_runtime_weights(self):
        import recoil
        before=self.console.path('delta-force').read_bytes()
        ident=next(iter(recoil.recoil_library.library()['weapons']))
        request={'action':'recoil_curve_defaults','game':'delta-force','baseline_id':ident,'magazine':43}
        actual=self.console.action(request)['curves']
        for axis in ('vertical','horizontal'):
            self.assertEqual(actual[axis],recoil.weights({'baseline_id':ident,'magazine':43},axis))
        self.assertEqual(self.console.path('delta-force').read_bytes(),before)
        self.assertEqual(self.console.action({**request,'baseline_id':None,'magazine':3})['curves'],
                         {'vertical':[1.0]*3,'horizontal':[1.0]*3})
        for changes in ({'magazine':True},{'magazine':501},{'baseline_id':'missing'},{'game':'valorant'}):
            with self.assertRaises(ValueError):self.console.action({**request,**changes})

    def test_delta_auto_flash_save_and_launch(self):
        from types import SimpleNamespace
        import models
        before=self.console.profile('delta-force')
        profile=self.console.save('delta-force',{'auto_flash':{'enabled':True}})
        profile=self.console.save('delta-force',{'auto_flash':{'min_height_px':180}})
        self.assertEqual(profile['auto_flash'],{'enabled':True,'min_height_px':180})
        self.assertEqual({k:v for k,v in profile.items() if k!='auto_flash'},before)
        for value in (0,2161,True,150.5):
            with self.assertRaises(ValueError):self.console.save('delta-force',{'auto_flash':{'min_height_px':value}})
        shutil.copyfile(ROOT/'profiles/cs2.json',self.root/'profiles/cs2.json')
        with self.assertRaises(ValueError):self.console.save('cs2',{'auto_flash':{'enabled':True}})
        args=SimpleNamespace(profile='delta-force',mode='hidg',preview=False,passthrough=False,
                             max_frames=0,telemetry=None,collect=None,video=None,mouse=None)
        argv=models.launch_command(profile,args)
        self.assertEqual(argv[argv.index('--auto-flash-height')+1],'180')
        self.assertEqual(argv[argv.index('--auto-flash-frames')+1],'2')
        for value in (0,11,True,2.5):
            with self.assertRaises(ValueError):self.console.save('delta-force',{'auto_flash':{'confirm_frames':value}})
        profile=self.console.save('delta-force',{'auto_flash':{'confirm_frames':1}})
        self.assertEqual(profile['auto_flash'],{'enabled':True,'min_height_px':180,'confirm_frames':1})
        argv=models.launch_command(profile,args)
        self.assertEqual(argv[argv.index('--auto-flash-frames')+1],'1')
        self.assertIn('--auto-fire-classes',argv)
        self.assertNotIn('--auto-fire',argv)
        args.mode='sim'
        self.assertNotIn('--auto-flash-height',models.launch_command(profile,args))

    def test_partial_form_edit_preserves_concurrent_calibration(self):
        self.console.save('delta-force',{'delay_ms':55.3})
        value=self.console.save('delta-force',{'control':{'integral_cap_scale':.1}})
        self.assertEqual(value['delay_ms'],55.3)
        self.assertEqual(value['control']['integral_cap_scale'],.1)

    def test_stop_is_idempotent_for_collected_transient_unit(self):
        commands=[]
        def command(argv):
            commands.append(argv)
            return 'not-found\n'
        self.console.command=command
        self.console.stop();self.console.stop()
        self.assertTrue(all(cmd[1]=='show' for cmd in commands))

    def test_capture_partial_save_preserves_camera_and_control(self):
        before=self.console.profile('delta-force')
        before['contract']['input']['shape']=[1,3,640,640]
        (self.root/'profiles/delta-force.json').write_text(json.dumps(before))
        got=self.console.save('delta-force',{'capture':{'source':'pc','pc':{'max_frame_age_ms':40}}})
        self.assertEqual(got['capture']['width'],before['capture'].get('width',1920))
        self.assertEqual(got['capture']['pc']['game'],'delta-force')
        self.assertEqual(got['control'],before['control'])
        for change in ({'source':'invalid'},{'width':640},{'pc':{'max_frame_age_ms':0}}):
            with self.assertRaises(ValueError):self.console.save('delta-force',{'capture':change})
        self.assertEqual(self.console.profile('delta-force'),got)

    def test_auto_fire_save_and_partial_update_preserve_aim(self):
        before=self.console.profile('delta-force')
        got=self.console.save('delta-force',{'auto_fire':{'enabled':True,'observe_only':True}})
        self.assertEqual(got['control'],before['control'])
        got=self.console.save('delta-force',{'auto_fire':{'min_confidence':.8}})
        self.assertTrue(got['auto_fire']['observe_only'])
        self.assertEqual(got['auto_fire']['min_confidence'],.8)
        got=self.console.save('delta-force',{'auto_fire':{'inset':-.25,'body_scale':2}})
        self.assertEqual(got['auto_fire']['inset'],-.25)
        self.assertEqual(got['auto_fire']['body_scale'],2)
        self.assertEqual(got['control'],before['control'])
        for value in ({'enabled':1},{'confirm_frames':0},{'override':True},{'inset':-1.01},{'body_scale':4.01}):
            with self.assertRaises(ValueError):self.console.save('delta-force',{'auto_fire':value})
        self.assertEqual(self.console.profile('delta-force'),got)

    def test_fast_association_save_validates_boolean_and_preserves_control(self):
        before=self.console.profile('delta-force')
        got=self.console.save('delta-force',{'tracking':{'fast_association':True}})
        self.assertTrue(got['tracking']['fast_association'])
        self.assertEqual(got['control'],before['control'])
        with self.assertRaises(ValueError):self.console.save('delta-force',{'tracking':{'fast_association':'yes'}})

    def test_middle_hip_toggle_preserves_other_tracking_preferences(self):
        for game in ('valorant','cs2'):
            shutil.copy2(ROOT/'profiles'/f'{game}.json',self.root/'profiles'/f'{game}.json')
        cs2=self.console.profile('cs2')
        self.console.save('valorant',{'tracking':{'fast_association':True}})
        got=self.console.save('valorant',{'tracking':{'middle_hip_toggle':True}})
        self.assertEqual(got['tracking'],{'fast_association':True,'middle_hip_toggle':True})
        self.assertEqual(self.console.profile('cs2'),cs2)
        with self.assertRaises(ValueError):self.console.save('valorant',{'tracking':{'middle_hip_toggle':1}})

    def test_model_variant_updates_format_labels_and_ads_policy(self):
        old=self.console.profile('delta-force')
        new=json.loads(json.dumps(old))
        new.update(engine='engine/yolo26.engine',labels=['body','head','teammate','ai','tool','down','fyb','laotai'],output_format='end2end')
        new['contract']={**new['contract'],'output_format':'end2end'}
        new['targets'].append({'label':'ai','y_percent':80,'ads_only':True})
        (self.root/'profiles/delta-force-yolo26-640.json').write_text(json.dumps(new))
        (self.root/'profiles/delta-force-640.json').write_text(json.dumps(old))
        got=self.console.save('delta-force',{'model_variant':'delta-force-yolo26-640','targets':old['targets']})
        self.assertEqual(got['labels'],new['labels'])
        self.assertEqual(got['output_format'],'end2end')
        self.assertEqual(got['targets'][-1],new['targets'][-1])
        got=self.console.save('delta-force',{'model_variant':'delta-force-640','targets':got['targets']})
        self.assertEqual(got['labels'],old['labels'])
        self.assertEqual(got['targets'],old['targets'])
        self.assertEqual(got['output_format'],'raw')

    def test_partial_control_save_preserves_hip_preferences(self):
        self.console.save('delta-force',{'control':{'hip_response_scale':.35,'hip_p_scale':1.275}})
        result=self.console.save('delta-force',{'control':{'response_scale':1.725,'p_scale':3,'i_scale':0,'d_scale':.035}})
        self.assertEqual(result['control']['hip_response_scale'],.35)
        self.assertEqual(result['control']['hip_p_scale'],1.275)
        self.assertEqual(result['control']['p_scale'],3)
        self.assertEqual(result['control']['d_scale'],.035)
        with self.assertRaises(ValueError):
            self.console.save('delta-force',{'control':{'d_scale':3.001}})

    def test_valorant_body_only_model_and_head_capable_rollback(self):
        legacy=ROOT/'profiles/valorant-legacy640.json'
        old=json.loads((legacy if legacy.exists() else ROOT/'profiles/valorant.json').read_text(encoding='utf-8'))
        new=json.loads(json.dumps(old));new.update(engine='engine/valorant-416.engine',
            labels=['body','orb','recon_device','negative','flash_1','flash_2','flash_3','flash_4'],
            targets=[{'label':'body','y_percent':80}],output_format='end2end',preprocess='crop')
        new['contract']={**new['contract'],'input':{**new['contract']['input'],'shape':[1,3,416,416]},
            'output':{**new['contract']['output'],'shape':[1,300,6]},'output_format':'end2end'}
        new['capture'].update(source='pc',pc={'game':'valorant','input_size':416,'crop_size':932})
        for name,p in [('valorant',old),('valorant-legacy640',old),('valorant-yolo26s-416',new)]:
            (self.root/'profiles'/f'{name}.json').write_text(json.dumps(p),encoding='utf-8')
        got=self.console.save('valorant',{'model_variant':'valorant-yolo26s-416'})
        self.assertEqual(got['targets'],new['targets']);self.assertNotIn('head',got['labels'])
        self.assertEqual(got['capture']['source'],'pc');self.assertEqual(got['capture']['pc']['crop_size'],932)
        self.assertEqual(got['speed'],old['speed']);self.assertEqual(got['delay_ms'],old['delay_ms'])
        self.console.save('valorant',{'targets':[{'label':'body','y_percent':87}]})
        got=self.console.save('valorant',{'model_variant':'valorant-legacy640'})
        self.assertEqual(got['targets'][0],next(t for t in old['targets'] if t['label']=='head'))
        self.assertEqual(got['targets'][1],{'label':'body','y_percent':87})
        self.assertEqual(got['capture']['pc']['input_size'],640)
        for changes in ({'model_variant':'apex-yolo26m-416'},{'model_variant':'valorant-yolo26s-416','capture':{'source':'camera'}}):
            with self.assertRaises(ValueError):self.console.save('valorant',changes)

    def test_apex_semantic_target_switch_and_legacy_round_trip(self):
        old=json.loads((ROOT/'profiles/apex.json').read_text(encoding='utf-8'))
        # Fixture explicitly models the legacy two-class detector regardless of
        # which model is currently installed in the developer's profiles.
        old.update(engine='engine/legacy-apex.engine',labels=['enemy','teammate'],
                   targets=[{'label':'enemy','y_percent':80}],output_format='raw')
        old['contract']={**old['contract'],'input':{**old['contract']['input'],'shape':[1,3,640,640]},
                         'output':{**old['contract']['output'],'shape':[1,6,8400]}}
        old['contract'].pop('output_format',None)
        old['capture'].update(source='camera');old['capture'].pop('pc',None)
        new=json.loads(json.dumps(old));new.update(engine='engine/apex-416.engine',
            labels=['body','teammate','down','fake'],targets=[{'label':'body','y_percent':80}],output_format='end2end',preprocess='crop')
        new['contract']={**new['contract'],'input':{**new['contract']['input'],'shape':[1,3,416,416]},
            'output':{**new['contract']['output'],'shape':[1,300,6]},'output_format':'end2end'}
        new['capture'].update(source='pc',pc={'game':'apex','input_size':416,'crop_size':932})
        for name,p in [('apex',old),('apex-legacy640',old),('apex-yolo26m-416',new)]:
            (self.root/'profiles'/f'{name}.json').write_text(json.dumps(p),encoding='utf-8')
        got=self.console.save('apex',{'model_variant':'apex-yolo26m-416'})
        self.assertEqual(got['targets'],new['targets'])
        self.assertEqual(got['labels'],new['labels'])
        self.assertEqual(got['capture']['source'],'pc')
        self.assertEqual(got['capture']['pc']['input_size'],416)
        self.assertEqual(got['speed'],old['speed']);self.assertEqual(got['delay_ms'],old['delay_ms'])
        self.console.save('apex',{'targets':[{'label':'body','y_percent':63,'y_pixels':2}]})
        got=self.console.save('apex',{'model_variant':'apex-legacy640'})
        self.assertEqual(got['targets'],[{'label':'enemy','y_percent':63,'y_pixels':2}]);self.assertEqual(got['output_format'],'raw')
        self.assertEqual(got['capture']['pc']['input_size'],640)
        with self.assertRaises(ValueError):self.console.save('apex',{'model_variant':'cs2-yolo26m-416'})

    def test_cs2_class_order_change_preserves_selected_faction_and_offsets(self):
        old=json.loads((ROOT/'profiles/cs2.json').read_text(encoding='utf-8'))
        old.update(labels=['none','ct_body','ct_head','t_body','t_head'],
            targets=[{'label':'t_head','y_percent':50},{'label':'t_body','y_percent':65}])
        new=json.loads(json.dumps(old));new.update(engine='engine/cs2-416.engine',
            labels=['ct_head','ct_body','t_head','t_body'],output_format='end2end',preprocess='crop')
        new['contract']={**new['contract'],'input':{**new['contract']['input'],'shape':[1,3,416,416]},
            'output':{**new['contract']['output'],'shape':[1,300,6]},'output_format':'end2end'}
        new['capture'].update(source='pc',pc={'game':'cs2','input_size':416,'crop_size':932})
        for name,p in [('cs2',old),('cs2-yolo26m-416',new)]:
            (self.root/'profiles'/f'{name}.json').write_text(json.dumps(p),encoding='utf-8')
        got=self.console.save('cs2',{'model_variant':'cs2-yolo26m-416'})
        self.assertEqual(got['targets'],old['targets'])
        self.assertEqual([got['labels'].index(t['label']) for t in got['targets']],[2,3])

    def setUp(self):
        self.directory=tempfile.TemporaryDirectory();self.addCleanup(self.directory.cleanup)
        self.root=Path(self.directory.name);(self.root/'profiles').mkdir()
        shutil.copy2(ROOT/'profiles/delta-force-640.json',self.root/'profiles/delta-force.json')
        self.console=Console(self.root)

    def test_profile_save_preserves_engine_and_unmentioned_settings(self):
        before=self.console.profile('delta-force')
        after=self.console.save('delta-force',{'fov':280})
        self.assertEqual(after['fov'],280)
        self.assertEqual(after['contract'],before['contract'])
        self.assertEqual(after['targets'],before['targets'])

    def test_model_contract_cannot_be_injected(self):
        for change in ({'engine':'/etc/shadow'},{'contract':{}},{'fov':float('nan')},{'fov':2001}):
            with self.assertRaises(ValueError):self.console.save('delta-force',change)
        self.assertEqual(self.console.save('delta-force',{'fov':2000})['fov'],2000)

    def test_paths_and_actions_are_allowlisted(self):
        for game in ('../delta-force','delta-force-1024','/etc/passwd'):
            with self.assertRaises(ValueError):self.console.profile(game)
        with self.assertRaises(ValueError):self.console.action({'action':'exec','command':'whoami'})

    def test_fan_action_only_applies_available_modes_and_requires_readback(self):
        status={'profiles':['quiet','cool'],'profile':'cool','rpm':4300}
        with patch('nano_fan.available_profiles',return_value=status['profiles']), \
                patch('nano_fan.fan_state',return_value=status), \
                patch.object(self.console,'command') as command:
            for mode in ('manual','full','cool; reboot',None,{}):
                with self.assertRaises(ValueError):
                    self.console.action({'action':'fan_profile','mode':mode})
            command.assert_not_called()
            self.assertEqual(self.console.action({'action':'fan_profile','mode':'cool'}),{'ok':True,'fan':status})
            argv=command.call_args.args[0]
            self.assertEqual(argv[0],sys.executable)
            self.assertEqual(Path(argv[1]).name,'nano_fan.py')
            self.assertEqual(argv[2:],['cool'])
            with self.assertRaises(ValueError):
                self.console.action({'action':'fan_profile','mode':'quiet'})

    def test_concurrent_mutations_rejected(self):
        self.console.lock.acquire()
        try:
            with self.assertRaises(ValueError):self.console.action({'action':'save','game':'delta-force','changes':{}})
        finally:self.console.lock.release()

    def test_failed_apply_restores_previous_config_and_running_mode(self):
        before=self.console.profile('delta-force')
        self.console.service=lambda:{'running':True,'game':'delta-force','assistance':True}
        launches=[]
        def launch(game,assistance):
            launches.append((game,assistance))
            if len(launches)==1:raise ValueError('model startup failed')
        self.console.launch=launch
        with self.assertRaises(ValueError):
            self.console.action({'action':'apply','game':'delta-force','changes':{'fov':280}})
        self.assertEqual(self.console.profile('delta-force'),before)
        self.assertEqual(launches,[('delta-force',True),('delta-force',True)])

    def test_http_origin_token_and_static_paths(self):
        server=ThreadingHTTPServer(('127.0.0.1',0),handler(self.console,'testtoken'))
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        url=f'http://127.0.0.1:{server.server_port}'
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self.assertIn(b'testtoken',opener.open(url).read())
        body=json.dumps({'action':'save','game':'delta-force','changes':{'fov':290}}).encode()
        for headers in ({},{'X-Nano-CSRF':'testtoken','Origin':'http://malicious.test'}):
            with self.assertRaises(urllib.error.HTTPError) as caught:
                opener.open(urllib.request.Request(url+'/api/action',body,headers))
            self.assertEqual(caught.exception.code,403)
        response=opener.open(urllib.request.Request(url+'/api/action',body,{'X-Nano-CSRF':'testtoken','Origin':url}))
        self.assertEqual(response.status,200)
        self.assertEqual(self.console.profile('delta-force')['fov'],290)
        with self.assertRaises(urllib.error.HTTPError):opener.open(url+'/../nano_backend.py')

    def test_poweroff_requires_authorized_confirmation(self):
        commands=[]
        self.console.command=commands.append
        with ThreadingHTTPServer(('127.0.0.1',0),handler(self.console,'testtoken')) as server:
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            try:
                url=f'http://127.0.0.1:{server.server_port}'
                opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
                headers={'X-Nano-CSRF':'testtoken','Origin':url}
                def send(confirm,headers):
                    body=json.dumps({'action':'poweroff','confirm':confirm}).encode()
                    return opener.open(urllib.request.Request(url+'/api/action',body,headers))
                for confirm,request_headers,status in ((True,{},403),(1,headers,400),(False,headers,400)):
                    with self.assertRaises(urllib.error.HTTPError) as caught:send(confirm,request_headers)
                    self.assertEqual(caught.exception.code,status)
                self.assertEqual(commands,[])
                with send(True,headers) as response:self.assertEqual(json.load(response),{'ok':True})
                self.assertEqual(commands,[['/usr/bin/systemd-run','--unit=jetson-nano-console-poweroff',
                                            '--on-active=3s','--timer-property=AccuracySec=100ms',
                                            '/usr/bin/systemctl','--no-block','poweroff']])
            finally:server.shutdown();thread.join()


    def test_pc_desktop_switch_and_portable_bundle_download(self):
        before=self.console.profile('delta-force')
        before['contract']['input']['shape']=[1,3,640,640]
        before['capture']['source']='pc'
        before['capture'].setdefault('pc',{}).update(input_size=640,crop_size=1280,desktop_width=2560,desktop_height=1440)
        (self.root/'profiles/delta-force.json').write_text(json.dumps(before),encoding='utf-8')
        saved=self.console.save('delta-force',{'capture':{'pc':{'desktop_width':1920,'desktop_height':1080}}})
        self.assertEqual((saved['capture']['pc']['desktop_width'],saved['capture']['pc']['desktop_height']),(1920,1080))
        self.assertEqual(saved['capture']['pc']['crop_size'],640)
        with self.assertRaises(ValueError):
            self.console.save('delta-force',{'capture':{'pc':{'desktop_width':1920,'desktop_height':1200}}})
        server=ThreadingHTTPServer(('127.0.0.1',0),handler(self.console,'testtoken'))
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        url=f'http://127.0.0.1:{server.server_port}'
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self.assertFalse(self.console.pc_client_info()['ready'])
        with self.assertRaises(urllib.error.HTTPError) as missing:
            opener.open(url+'/download/display-link.zip')
        self.assertEqual(missing.exception.code,404)
        bundle=self.console.pc_client_path()
        bundle.parent.mkdir(parents=True,exist_ok=True)
        payload=b'PK\x03\x04portable-test-bundle'
        bundle.write_bytes(payload)
        info=self.console.pc_client_info()
        self.assertTrue(info['ready'])
        self.assertEqual(info['size_bytes'],len(payload))
        with opener.open(url+'/download/display-link.zip') as response:
            self.assertEqual(response.status,200)
            self.assertEqual(response.read(),payload)
            self.assertIn('display-link.zip',response.headers.get('Content-Disposition',''))


if __name__=='__main__':unittest.main()
