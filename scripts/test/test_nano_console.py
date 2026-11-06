import importlib.util
import json
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'webui'))
from nano_backend import Console
from nano_server import handler
from http.server import ThreadingHTTPServer


class ConsoleTests(unittest.TestCase):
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
        self.console.save('delta-force',{'control':{'hip_response_scale':.35}})
        result=self.console.save('delta-force',{'control':{'response_scale':.7}})
        self.assertEqual(result['control']['hip_response_scale'],.35)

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
        for change in ({'engine':'/etc/shadow'},{'contract':{}},{'fov':float('nan')},{'fov':1001}):
            with self.assertRaises(ValueError):self.console.save('delta-force',change)

    def test_paths_and_actions_are_allowlisted(self):
        for game in ('../delta-force','delta-force-1024','/etc/passwd'):
            with self.assertRaises(ValueError):self.console.profile(game)
        with self.assertRaises(ValueError):self.console.action({'action':'exec','command':'whoami'})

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


if __name__=='__main__':unittest.main()
