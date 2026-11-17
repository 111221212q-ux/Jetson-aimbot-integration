import json,sys,unittest,tempfile
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'scripts'));sys.path.insert(0,str(ROOT/'webui'))
import recoil,models
from nano_backend import Console

class RecoilTests(unittest.TestCase):
    def test_delta_shared_drop_applies_only_to_snipers_and_arms_slot_fire(self):
        p=json.loads((ROOT/'profiles/delta-force-640.json').read_text(encoding='utf-8'))
        c=recoil.defaults()
        sr='18020000008'
        c['weapons']['sr']=recoil.recoil_library.card(sr,(.5,.5))
        c['weapons']['m700']=recoil.weapon('M700')
        c['weapons']['m700']['ballistics']={'velocity_mps':931,'ads_ms':550}
        c.update(active_weapon='sr',slots={'1':'sr','2':'m700'},
                 shared_drop=dict(enabled=True,distance_m=300,body_px=0,zero_m=0,vfov_deg=30,scale=1.7))
        p['recoil']=recoil.validate(c)
        p['auto_fire']={'enabled':False,'observe_only':False,'min_confidence':.65}
        args=SimpleNamespace(profile='delta-force',mode='hidg',preview=False,passthrough=False,
                             max_frames=0,telemetry=None,collect=None,video=None,mouse=None)
        argv=models.launch_command(p,args)
        self.assertNotIn('--auto-fire',argv)
        self.assertIn('--secondary-auto-fire',argv)
        for flag,value in {'--auto-fire-mode':'live','--auto-fire-confidence':'0.65',
                           '--ballistics-slot2':'931 0 300 0 30 1.7',
                           '--sniper-ads-slot2':'550','--recoil-slot2':'off'}.items():
            self.assertEqual(argv[argv.index(flag)+1],value)
        self.assertNotIn('--sniper-ads-slot1',argv)
        self.assertNotIn('--ballistics-slot0',argv)
        self.assertNotIn('--ballistics-slot1',argv)
        self.assertEqual(recoil.weapon_velocity(c['weapons']['sr']),330)
        self.assertEqual(recoil.merge(c,{'shared_drop':{'scale':2}})['shared_drop']['distance_m'],300)
        with self.assertRaises(ValueError):recoil.merge(c,{'shared_drop':{'velocity_mps':931}})
        with self.assertRaises(ValueError):recoil.merge(c,{'shared_drop':{'distance_m':0}})

    def test_apex_s31_library_and_burst_schedule(self):
        library=recoil.recoil_library
        weapons=library.metadata('apex')['weapons']
        self.assertEqual(sum(w['available'] for w in weapons.values()),18)
        self.assertFalse(weapons['apex-wingman-akimbo']['available'])
        self.assertEqual(weapons['apex-wingman-akimbo']['burst']['rounds'],2)
        for ident,group,period,first,gap in (
            ('apex-hemlok-burst-ar',3,60000/930,0,250),
            ('apex-nemesis-burst-ar',4,60000/1080,0,310-(310-180)/6),
            ('apex-prowler-burst-pdw',5,60000/1260,0,230),
            ('apex-re-45-burst',3,40,400,160),
        ):
            with self.subTest(weapon=ident):
                w=library.card(ident,(.5,.5))
                w.update(base_vertical_px=3,magazine=32)
                c=dict(enabled=True,observe_only=False,active_weapon=ident,weapons={ident:w})
                payload=recoil.runtime(c).split()
                self.assertEqual(payload[:3],['NRC5','NRC1','0'])
                self.assertEqual(payload[4:8],['32',str(group),'0','0'])
                self.assertAlmostEqual(float(payload[3]),period)
                pauses=list(map(float,payload[10::3]))
                self.assertAlmostEqual(pauses[0],first)
                self.assertEqual(pauses[1:group],[0]*(group-1))
                self.assertAlmostEqual(pauses[group]+period,gap)
                self.assertAlmostEqual(recoil.trajectory(c)[group+1][0],first+group*period+gap)
                if group==4:self.assertAlmostEqual(pauses[24]+period,180)
                w['rpm']*=.5
                self.assertAlmostEqual(recoil._shot_timing(w)[0],2*period)

    def test_sniper_ballistics_and_ads_work_with_recoil_off(self):
        p=json.loads((ROOT/'profiles/delta-force-640.json').read_text(encoding='utf-8'))
        c=recoil.defaults();c['weapons']['sniper']=recoil.weapon('SV-98');c['slots']={'2':'sniper'}
        p['recoil']=recoil.validate(c)
        args=SimpleNamespace(profile='delta-force',mode='hidg',preview=False,passthrough=False,
                             max_frames=0,telemetry=None,collect=None,video=None,mouse=None)
        argv=models.launch_command(p,args)
        self.assertEqual(argv[argv.index('--sniper-ads-slot2')+1],'300')
        self.assertNotIn('--sniper-ads-slot0',argv)
        self.assertNotIn('--ballistics-slot2',argv)
        self.assertNotIn('--recoil-slot1',argv)
        self.assertEqual(argv[argv.index('--recoil-slot2')+1],'off')
        p['recoil']=recoil.merge(c,{'weapons':{'sniper':{'ballistics':{
            'enabled':True,'velocity_mps':800,'distance_m':300,'vfov_deg':30,'ads_ms':425}}}})
        argv=models.launch_command(p,args)
        self.assertEqual(argv[argv.index('--ballistics-slot2')+1],'800 0 300 0 30 1')
        self.assertEqual(argv[argv.index('--sniper-ads-slot2')+1],'425')
        merged=recoil.merge(p['recoil'],{'weapons':{'sniper':{'ballistics':{'ads_ms':0}}}})
        self.assertEqual(merged['weapons']['sniper']['ballistics']['velocity_mps'],800)
        for value in (-1,2001,300.5,True):
            with self.assertRaises(ValueError):recoil.merge(c,{'weapons':{'sniper':{'ballistics':{'ads_ms':value}}}})
        with self.assertRaises(ValueError):recoil.merge(c,{'weapons':{'thompson':{'ballistics':{'enabled':True}}}})
        args.profile='cs2'
        self.assertNotIn('--sniper-ads-slot2',models.launch_command(p,args))

    def test_stored_weapon_lead_is_accepted_without_enabling_ballistics(self):
        p=json.loads((ROOT/'profiles/delta-force-640.json').read_text(encoding='utf-8'))
        c=recoil.defaults()
        c['weapons']['m7']=recoil.weapon('M7')
        c['slots']={'1':'m7','2':'thompson'}
        patch={'velocity_mps':893,'distance_m':300,'lead_scale':.5}
        p['recoil']=recoil.merge(c,{'weapons':{'m7':{'ballistics':patch}}})
        args=SimpleNamespace(profile='delta-force',mode='hidg',preview=False,passthrough=False,
                             max_frames=0,telemetry=None,collect=None,video=None,mouse=None)
        argv=models.launch_command(p,args)
        self.assertNotIn('--ballistics-slot1',argv)
        self.assertEqual(argv[argv.index('--tracking-lead')+1].split()[:3],['0','0','0'])
        self.assertNotIn('--sniper-ads-slot1',argv)

    def test_weapon_slot_round_trip_and_launch(self):
        p=json.loads((ROOT/'profiles/delta-force-640.json').read_text(encoding='utf-8'))
        c=recoil.defaults()
        c['weapons']['thompson']['base_vertical_px']=10
        c['weapons']['other']=recoil.weapon('第二把枪')
        c['weapons']['other']['base_vertical_px']=20
        c=recoil.merge(c,{'enabled':True,'slots':{'1':'thompson','2':'other'}})
        p['recoil']=c
        args=SimpleNamespace(profile='delta-force',mode='hidg',preview=False,passthrough=False,
                             max_frames=0,telemetry=None,collect=None,video=None,mouse=None)
        argv=models.launch_command(p,args)
        slot1=argv[argv.index('--recoil-slot1')+1]
        slot2=argv[argv.index('--recoil-slot2')+1]
        self.assertEqual(slot1,recoil.runtime(c))
        self.assertNotEqual(slot1,slot2)
        p['recoil']=recoil.merge(c,{'slots':{'2':None}})
        self.assertEqual(p['recoil']['slots'],{'1':'thompson','2':None})
        argv=models.launch_command(p,args)
        self.assertNotIn('--recoil-slot1',argv)
        self.assertNotIn('--recoil-slot2',argv)
        for invalid in ({'3':'thompson'},{'1':'missing'},{'2':[]},False):
            with self.assertRaises(ValueError):recoil.merge(c,{'slots':invalid})
        args.profile='apex'
        self.assertNotIn('--recoil-slot1',models.launch_command(p,args))

    def test_manual_amplitude_needs_no_measurement_history(self):
        c=recoil.defaults();c['enabled']=True;c['observe_only']=False
        w=c['weapons']['thompson'];w.update(base_vertical_px=10,base_horizontal_px=10,linked_axes=False)
        self.assertEqual(w['tests'],[])
        self.assertTrue(recoil.runtime(c).startswith('NRC1 0 '))
        w['base_vertical_px']=0
        self.assertNotEqual(recoil.trajectory(c)[-1][1],0)
        self.assertEqual(recoil.trajectory(c)[-1][2],0)
        w['base_horizontal_px']=0
        with self.assertRaisesRegex(ValueError,'手调'):recoil.validate(c)

    def test_wide_manual_ranges_and_numeric_boundaries(self):
        c=recoil.defaults();w=c['weapons']['thompson']
        w.update(base_vertical_px=10,base_horizontal_px=-10,gain_x=20,gain_y=20,
                 px_per_count_x=1000,px_per_count_y=1000)
        recoil.validate(c)
        for key,value in [('gain_x',20.01),('gain_y',-1),('px_per_count_x',1000.01),('px_per_count_y',0),('gain_y',float('inf'))]:
            copy=deepcopy(c);copy['weapons']['thompson'][key]=value
            with self.assertRaises(ValueError):recoil.validate(copy)

    def test_console_seed_is_recoil_only_and_keeps_calibration(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'profiles').mkdir()
            p=json.loads((ROOT/'profiles/delta-force-640.json').read_text(encoding='utf-8'))
            p['recoil']=recoil.defaults()
            (root/'profiles/delta-force.json').write_text(json.dumps(p),encoding='utf-8')
            console=Console(root)
            got=console.action({'action':'recoil_seed','game':'delta-force'})['profile']
            self.assertEqual(len(got['recoil']['weapons']),69)
            self.assertEqual({k:v for k,v in got.items() if k!='recoil'}, {k:v for k,v in p.items() if k!='recoil'})
            self.assertEqual(console.action({'action':'recoil_seed','game':'delta-force'})['profile'],got)
            with self.assertRaises(ValueError):console.action({'action':'recoil_seed','game':'cs2'})

    def test_final_build_plot_does_not_apply_multiplier_twice(self):
        c=recoil.defaults();w=c['weapons']['thompson']
        w.update(base_vertical_px=10,base_horizontal_px=10,linked_axes=True,
            curve_reference={'vertical_multiplier':.54,'horizontal_multiplier':.54})
        t,x,y=recoil.trajectory(c)[-1]
        self.assertAlmostEqual(y,350/w['px_per_count_y'])
        self.assertAlmostEqual(x,-350/w['px_per_count_x'])
        w['vertical_multiplier']=.27
        self.assertAlmostEqual(recoil.trajectory(c)[-1][2],175/w['px_per_count_y'])

    def test_shared_image_shape_fits_one_amplitude(self):
        c=recoil.defaults();w=c['weapons']['thompson']
        w.update(linked_axes=True,curve_reference={'vertical_multiplier':.54,'horizontal_multiplier':.54},
            horizontal_curve=[-.5]*10+[.4]*25)
        # The final-build reference has no additional .54 scaling.
        c=recoil.fit(c,{'mode':'baseline','shots':35,'up_px':350,'right_px':50})
        w=c['weapons']['thompson'];self.assertAlmostEqual(w['base_vertical_px'],10)
        self.assertAlmostEqual(w['base_horizontal_px'],10)
        trajectory=recoil.trajectory(c)
        self.assertGreater(trajectory[1][1],0)
        self.assertLess(trajectory[-1][1],0)

    def test_invalid_curve_reference_rejected(self):
        for change in ({'vertical_multiplier':0},{'horizontal_multiplier':float('nan')},{'run':'shell'},{'image_sha256':'bad'}):
            c=recoil.defaults();c['weapons']['thompson']['curve_reference']=change
            with self.assertRaises(ValueError):recoil.validate(c)

    def test_card_is_relative_and_no_amplitude_is_invented(self):
        c=recoil.defaults();w=c['weapons']['thompson'];self.assertIsNone(recoil.runtime(c))
        self.assertEqual((w['rpm'],w['magazine'],w['vertical_multiplier']),(900,35,.54))
        self.assertEqual(recoil.trajectory(c)[-1][1:],(0,0))
        c['enabled']=True
        with self.assertRaises(ValueError):recoil.validate(c)

    def test_baseline_and_residual_have_physical_units(self):
        c=recoil.fit(recoil.defaults(),{'mode':'baseline','shots':35,'up_px':189,'right_px':-18.9})
        w=c['weapons']['thompson'];self.assertAlmostEqual(w['base_vertical_px'],10)
        self.assertAlmostEqual(w['base_horizontal_px'],-1)
        t,x,y=recoil.trajectory(c)[-1]
        self.assertAlmostEqual(t,35*60000/900);self.assertAlmostEqual(y,189/w['px_per_count_y'])
        self.assertAlmostEqual(x,18.9/w['px_per_count_x'])
        c=recoil.fit(c,{'mode':'residual','shots':35,'up_px':-18.9,'right_px':1.89})
        self.assertAlmostEqual(c['weapons']['thompson']['base_vertical_px'],9)
        self.assertAlmostEqual(c['weapons']['thompson']['base_horizontal_px'],-.9)

    def test_multiplier_changes_amplitude_and_rpm_only_changes_timing(self):
        c=recoil.defaults();w=c['weapons']['thompson'];w['base_vertical_px']=10
        before=recoil.trajectory(c)[-1];w['vertical_multiplier']/=2;w['rpm']/=2
        after=recoil.trajectory(c)[-1];self.assertAlmostEqual(after[0],before[0]*2);self.assertAlmostEqual(after[2],before[2]/2)
        w['stability_multiplier']=.01;self.assertEqual(recoil.trajectory(c)[-1],after)

    def test_reference_runtime_uses_native_screen_pixels(self):
        c=recoil.fit(recoil.defaults(),{'mode':'baseline','shots':35,'up_px':189,'right_px':-18.9})
        c.update(mode='reference',enabled=True,observe_only=False)
        w=c['weapons']['thompson']
        payload=recoil.runtime(c)
        self.assertEqual(payload.split()[:2],['NRC2','0'])
        self.assertAlmostEqual(recoil.trajectory(c)[-1][1],18.9)
        self.assertAlmostEqual(recoil.trajectory(c)[-1][2],189)
        w['px_per_count_y']*=2
        self.assertEqual(recoil.runtime(c),payload)
        with self.assertRaises(ValueError):recoil.merge(c,{'mode':'unknown'})

    def test_weighted_partial_burst_fit(self):
        c=recoil.defaults();w=c['weapons']['thompson'];w['vertical_curve']=[2]*5+[1]*30
        c=recoil.fit(c,{'mode':'baseline','shots':5,'up_px':54,'right_px':0})
        self.assertAlmostEqual(c['weapons']['thompson']['base_vertical_px'],10)

    def test_combined_direct_percentage_round_trip_and_wall_fit(self):
        c=recoil.fit(recoil.defaults(),{'mode':'baseline','shots':35,'up_px':189,'right_px':0})
        c.update(mode='combined',enabled=True,observe_only=False)
        default=recoil.runtime(c).split()
        self.assertEqual(default[0],'NRC3')
        for percent in (0,25.5,100):
            adjusted=recoil.merge(c,{'combined_direct_percent':percent})
            payload=recoil.runtime(adjusted).split()
            self.assertEqual(payload[0],'NRC4')
            self.assertEqual(float(payload[6]),percent)
            self.assertEqual(payload[7:],default[6:])
        for value in (-1,101,True,None,float('inf')):
            with self.assertRaises(ValueError):recoil.merge(c,{'combined_direct_percent':value})
        residual={'mode':'residual','shots':35,'up_px':18.9,'right_px':0}
        adjusted=recoil.fit(recoil.merge(c,{'combined_direct_percent':25}),residual)
        self.assertAlmostEqual(adjusted['weapons']['thompson']['base_vertical_px'],14)
        with self.assertRaises(ValueError):recoil.fit(recoil.merge(c,{'combined_direct_percent':0}),residual)

    def test_invalid_measurements_and_zero_gain(self):
        for change in ({'shots':0},{'shots':36},{'up_px':float('nan')},{'mode':'shell'},{'extra':1}):
            with self.assertRaises(ValueError):recoil.fit(recoil.defaults(),{'mode':'baseline','shots':35,'up_px':10,'right_px':0,**change})
        c=recoil.defaults();c['weapons']['thompson']['gain_y']=0
        with self.assertRaises(ValueError):recoil.fit(c,{'mode':'residual','shots':35,'up_px':10,'right_px':0})

    def test_merge_preserves_other_weapons_and_fields(self):
        c=recoil.defaults();c['weapons']['other']=recoil.weapon('其他枪')
        got=recoil.merge(c,{'weapons':{'thompson':{'rpm':800}}})
        self.assertEqual(got['weapons']['other'],c['weapons']['other'])
        self.assertEqual(got['weapons']['thompson']['magazine'],35)
        with self.assertRaises(ValueError):recoil.merge(c,{'weapons':{'thompson':{'command':'bad'}}})
        with self.assertRaises(ValueError):recoil.merge(c,{'weapons':{'thompson':{'base_vertical_px':10000,'px_per_count_y':.0001}}})

    def test_console_save_fit_and_launch_do_not_change_aim(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'profiles').mkdir();p=json.loads((ROOT/'profiles/delta-force-640.json').read_text(encoding='utf-8'))
            (root/'profiles/delta-force.json').write_text(json.dumps(p),encoding='utf-8');console=Console(root)
            got=console.save('delta-force',{'recoil':recoil.defaults()})
            self.assertEqual(got['control'],p['control'])
            result=console.action({'action':'recoil_fit','game':'delta-force','recoil':got['recoil'],'measurement':{'mode':'baseline','shots':35,'up_px':189,'right_px':0}})
            self.assertEqual(console.profile('delta-force')['recoil'],got['recoil'])
            fitted=result['recoil'];fitted['enabled']=True
            got=console.save('delta-force',{'recoil':fitted});self.assertEqual(got['capture'],p['capture'])
            args=SimpleNamespace(profile='delta-force',preview=False,passthrough=False,mode='hidg',max_frames=0,telemetry=None,collect=None,video=None,mouse=None)
            command=models.launch_command(got,args);self.assertIn('--recoil-data',command)
            data=command[command.index('--recoil-data')+1];self.assertTrue(data.startswith('NRC1 1 '))
            fitted['observe_only']=False;got['recoil']=fitted;args.mode='sim'
            with self.assertRaises(ValueError):models.launch_command(got,args)

if __name__=='__main__':unittest.main()
