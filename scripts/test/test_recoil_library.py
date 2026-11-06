import json
import math
from pathlib import Path
import sys
import unittest
from copy import deepcopy

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'scripts'))
import recoil
import recoil_library as library
from import_dfttk_recoil import convert


class LibraryTests(unittest.TestCase):
    def test_all_source_cards_and_extended_magazines_are_bounded(self):
        data=library.library()
        self.assertEqual(len(data['weapons']),69)
        self.assertEqual(sum(b['available'] for b in library.metadata()['weapons'].values()),67)
        for ident,b in data['weapons'].items():
            for n in (b['magazine'],500):
                with self.subTest(weapon=ident,rounds=n):
                    c={'enabled':False,'active_weapon':'gun','weapons':{'gun':library.card(ident,(.5,.6))}}
                    w=c['weapons']['gun'];w['magazine']=n
                    w['base_vertical_px']=w['base_horizontal_px']=1
                    curve=recoil.trajectory(c)
                    self.assertEqual(len(curve),n+1)
                    self.assertTrue(all(math.isfinite(v) for p in curve for v in p))
                    self.assertLessEqual(max(abs(v) for a in library.curves(ident,n) for v in a),10)

    def test_thompson_mismatched_axes_use_source_loop_not_extrapolation(self):
        b=library.baseline('18020000046')
        p=library.increments(b['pattern'],63)
        self.assertEqual(p[0],(0,8.06))
        self.assertAlmostEqual(p[29][0],-1.02)
        self.assertAlmostEqual(p[29][1],7.42)
        self.assertAlmostEqual(p[30][1],3.8)
        self.assertEqual(p[31],p[0])
        self.assertEqual(p[62],p[0])
        x35,y35=library.curves('18020000046',35)
        x70,y70=library.curves('18020000046',70)
        self.assertEqual(x35,x70[:35]);self.assertEqual(y35,y70[:35])

    def test_missing_axis_loop_holds_last_initial_value(self):
        pattern={'continuousFire':{'horizontalValues':[1,2],'verticalValues':[3]},
                 'loop':{'verticalValues':[4,5,6]}}
        self.assertEqual(library.increments(pattern,6),[(1,3),(2,3),(2,4),(2,5),(2,6),(2,4)])
        with self.assertRaises(ValueError):library.increments({'singleShot':{'verticalValues':[float('nan')]}},1)

    def test_seed_is_idempotent_and_keeps_active_build(self):
        before=recoil.defaults();before['weapons']['thompson']['gain_y']=.9
        c=library.seed(before,(.5,.6));recoil.validate(c)
        self.assertEqual(len(c['weapons']),69)
        self.assertEqual(c,library.seed(c,(1,1)))
        self.assertEqual(before['weapons']['thompson']['vertical_curve'],[])
        self.assertEqual(c['active_weapon'],'thompson')
        w=c['weapons']['thompson']
        self.assertEqual((w['magazine'],w['rpm'],w['vertical_multiplier'],w['gain_y']),(35,900,.54,.9))
        self.assertEqual(w['base_vertical_px'],0)
        for key,w in c['weapons'].items():
            if key!='thompson':self.assertEqual((w['vertical_multiplier'],w['horizontal_multiplier']),(1,1))
        self.assertLess(len(json.dumps({'action':'save','game':'delta-force','changes':{'recoil':c}}).encode()),65536)

    def test_custom_measured_curve_is_not_replaced(self):
        c=recoil.defaults();w=c['weapons']['thompson']
        w.update(base_vertical_px=3,vertical_curve=[2]*35,tests=[{'shots':35}])
        got=library.seed(c,(.5,.6))
        self.assertEqual(got['weapons']['thompson'],w)
        self.assertEqual(len(got['weapons']),70)
        self.assertEqual(got,library.seed(got,(.5,.6)))

    def test_bare_reference_scales_once_and_fit_has_native_units(self):
        c=library.seed(recoil.defaults(),(.5,.6))
        c['active_weapon']='df-18010000001';w=c['weapons'][c['active_weapon']]
        w['base_vertical_px']=w['base_horizontal_px']=4
        p=recoil.trajectory(c);w['vertical_multiplier']=w['horizontal_multiplier']=.54
        q=recoil.trajectory(c)
        for before,after in zip(p,q):
            self.assertAlmostEqual(before[1]*.54,after[1]);self.assertAlmostEqual(before[2]*.54,after[2])
        w['base_vertical_px']=w['base_horizontal_px']=0
        fitted=recoil.fit(c,{'mode':'baseline','shots':w['magazine'],
                            'up_px':q[-1][2]*.6,'right_px':-q[-1][1]*.5})
        self.assertAlmostEqual(fitted['weapons'][c['active_weapon']]['base_vertical_px'],4)
        self.assertAlmostEqual(fitted['weapons'][c['active_weapon']]['base_horizontal_px'],4)

    def test_unknown_ids_and_zero_placeholders_cannot_enable(self):
        c=library.seed(recoil.defaults(),(.5,.6))
        c['enabled']=True;c['active_weapon']='df-18070000006'
        c['weapons'][c['active_weapon']]['base_vertical_px']=1
        with self.assertRaisesRegex(ValueError,'全为0'):recoil.validate(c)
        c['enabled']=False;c['weapons'][c['active_weapon']]['baseline_id']='../../missing'
        with self.assertRaisesRegex(ValueError,'裸枪'):recoil.validate(c)
        with self.assertRaises(ValueError):library.baseline(None)

    def test_source_converter_uses_ads_reference_not_hip(self):
        pattern={'continuousFire':{'verticalValues':[2]}}
        p={'payload':{'weaponId':'gun','display':{'strings':{'gun':'Example'}},
            'weapon':{'references':{'aimingProfileId':'aim'},'fireControl':{'fireIntervalSeconds':.1,'supportedModes':['Auto']},'ammunition':{'clipCapacity':30}},
            'handling':{'aimingProfiles':{'aim':{'adsRecoilProfileId':'ads'}},'recoilProfiles':{'ads':pattern,'hip':{}}}}}
        got=convert(p,{'sha256':'test'})
        self.assertEqual(got['pattern'],pattern);self.assertEqual(got['rpm'],600)
        self.assertEqual(got['magazine'],30)


if __name__=='__main__':unittest.main()
