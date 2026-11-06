import json,sys,unittest,tempfile
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'scripts'));sys.path.insert(0,str(ROOT/'webui'))
import recoil,models
from nano_backend import Console

class RecoilTests(unittest.TestCase):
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
