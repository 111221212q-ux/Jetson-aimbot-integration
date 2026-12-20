"""Profile contract tests, independent of TensorRT and physical devices."""
import argparse
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

SOURCE = Path(__file__).resolve().parents[1] / "models.py"
spec = importlib.util.spec_from_file_location("models", SOURCE)
models = importlib.util.module_from_spec(spec)
spec.loader.exec_module(models)


class Profiles(unittest.TestCase):
    def test_pc_native640_contract_and_coordinate_units(self):
        self.profile['contract']['input']['shape']=[1,3,640,640]
        self.profile['capture'].update(source='pc',width=1920,height=1080,pc={'game':'delta-force'})
        self.profile['preprocess']='crop'
        cmd=models.launch_command(models.validate_profile(self.profile),self.args)
        self.assertEqual(cmd[cmd.index('--capture-size')+1],'640x640')
        self.assertEqual(float(cmd[cmd.index('--pc-coordinate-scale')+1]),1440/1080)
        self.assertEqual(cmd[cmd.index('--pc-game-code')+1],'1')
        self.assertIn('--cuda-graph',cmd)
        self.assertNotIn('--mjpeg-roi',cmd)
        self.profile['preprocess']='letterbox'
        with self.assertRaises(ValueError):models.validate_profile(self.profile)
        self.profile['preprocess']='crop'
        self.profile['capture']['pc']['desktop_width']=1920
        with self.assertRaises(ValueError):models.validate_profile(self.profile)

    def test_pc_malformed_settings_rejected(self):
        for settings in ({'port':True},{'port':0},{'nominal_fps':0},{'cuda_graph':'yes'},
                         {'desktop_width':639},{'max_frame_age_ms':float('nan')},{'game':'unknown'}, {'unknown':1}):
            self.profile['capture']['pc']=settings
            with self.assertRaises(ValueError):models.validate_profile(self.profile)

    def test_auto_fire_defaults_to_off_and_maps_labels(self):
        self.assertNotIn('--auto-fire',models.launch_command(self.profile,self.args))
        self.profile['labels']=['head','ai','body','teammate']
        self.profile['auto_fire']={'enabled':True,'confirm_frames':1}
        cmd=models.launch_command(models.validate_profile(self.profile),self.args)
        self.assertEqual(cmd[cmd.index('--auto-fire-frames')+1],'1')
        self.assertEqual(cmd[cmd.index('--auto-fire-mode')+1],'observe')
        self.assertEqual(cmd[cmd.index('--auto-fire-classes')+1],'0,2')
        self.assertEqual(cmd[cmd.index('--auto-fire-ai-class')+1],'1')
        self.assertEqual(cmd[cmd.index('--auto-fire-body-class')+1],'2')
        self.assertEqual(cmd[cmd.index('--auto-fire-body-scale')+1],'1')
        self.assertNotIn('--auto-fire-allow-ai',cmd)
        self.profile['auto_fire'].update(observe_only=False,allow_ai=True)
        with self.assertRaises(ValueError):models.launch_command(self.profile,self.args)
        self.args.mode='hidg'
        cmd=models.launch_command(self.profile,self.args)
        self.assertEqual(cmd[cmd.index('--auto-fire-mode')+1],'live')
        self.assertIn('--auto-fire-allow-ai',cmd)

    def test_auto_fire_rejects_invalid_and_unknown_fields(self):
        for key,value in [('enabled','true'),('observe_only',1),('allow_ai',None),
                          ('min_confidence',float('nan')),('min_confidence',1.1),
                          ('inset',.5),('inset',-1.01),('inset',float('nan')),
                          ('body_scale',.09),('body_scale',4.01),('body_scale',True),('body_scale',float('inf')),
                          ('confirm_frames',True),('confirm_frames',0),
                          ('confirm_frames',2.5),('unknown',True)]:
            self.profile['auto_fire']={key:value}
            with self.assertRaises(ValueError):models.validate_profile(self.profile)

    def test_signed_fire_expansion_and_label_order_reach_cli(self):
        self.profile['labels']=['body','head','ai']
        self.profile['auto_fire']={'enabled':True,'inset':-.25,'body_scale':2}
        cmd=models.launch_command(models.validate_profile(self.profile),self.args)
        self.assertEqual(cmd[cmd.index('--auto-fire-body-class')+1],'0')
        self.assertEqual(cmd[cmd.index('--auto-fire-body-scale')+1],'2')
        self.assertEqual(cmd[cmd.index('--auto-fire-inset')+1],'-0.25')
        for inset in (-1,.45):
            for scale in (.1,4):
                self.profile['auto_fire'].update(inset=inset,body_scale=scale)
                models.validate_profile(self.profile)
        self.profile['labels']=['head','ai']
        self.profile['targets']=[{'label':'head','y_percent':50}]
        self.assertNotIn('--auto-fire-body-class',models.launch_command(self.profile,self.args))

    def test_auto_fire_requires_ads_in_aim_trigger(self):
        self.profile['auto_fire']={'enabled':True}
        self.profile['aim_key']='fire'
        with self.assertRaises(ValueError):models.validate_profile(self.profile)
        self.profile['auto_fire']['enabled']=False
        models.validate_profile(self.profile)

    def test_cs2_fire_classes_follow_explicit_target_faction(self):
        self.profile['labels']=['ct_head','ct_body','t_head','t_body','teammate']
        self.profile['auto_fire']={'enabled':True}
        for prefix,classes,body in [('t','2,3','3'),('ct','0,1','1')]:
            self.profile['targets']=[{'label':prefix+'_head','y_percent':50},{'label':prefix+'_body','y_percent':65}]
            command=models.launch_command(models.validate_profile(self.profile),self.args)
            self.assertEqual(command[command.index('--auto-fire-classes')+1],classes)
            self.assertEqual(command[command.index('--auto-fire-body-class')+1],body)
        self.profile['targets']=[{'label':'teammate','y_percent':50}]
        command=models.launch_command(models.validate_profile(self.profile),self.args)
        self.assertNotIn('--auto-fire-classes',command)
        self.assertNotIn('--auto-fire-body-class',command)

    def test_cs2_side_button_factions_follow_model_label_order(self):
        self.args.mode='hidg'
        self.args.profile='cs2'
        self.profile['labels']=['none','ct_body','ct_head','t_body','t_head']
        self.profile['targets']=[{'label':'t_head','y_percent':50},
                                 {'label':'t_body','y_percent':65,'ads_only':True}]
        self.profile['tracking']={'middle_hip_toggle':True}
        command=models.launch_command(models.validate_profile(self.profile),self.args)
        def flag(name):
            return command[command.index(name)+1]
        self.assertEqual(flag('--cs2-factions'),'2 1 4 3')
        self.assertEqual(flag('-c'),'4,3,2,1')
        self.assertEqual(flag('--target-offsets'),'50,65,50,65')
        self.assertEqual(flag('--ads-classes'),'3,1')
        self.assertEqual(flag('--auto-fire-classes'),'1,2,3,4')
        self.profile['auto_fire']={'enabled':True}
        command=models.launch_command(models.validate_profile(self.profile),self.args)
        self.assertEqual(flag('--auto-fire-burst'),'100 400 1 2')
        self.profile['auto_fire']['burst_wait_ms']=550
        command=models.launch_command(models.validate_profile(self.profile),self.args)
        self.assertEqual(flag('--auto-fire-burst'),'100 550 1 2')
        self.profile['targets'].insert(0,{'label':'ct_body','y_percent':55})
        command=models.launch_command(models.validate_profile(self.profile),self.args)
        self.assertEqual(flag('-c'),'1,4,3')
        self.assertEqual(flag('--target-offsets'),'55,50,65')
        self.args.mode='sim'
        command=models.launch_command(self.profile,self.args)
        self.assertNotIn('--cs2-factions',command)
        self.assertNotIn('--auto-fire-burst',command)

    def test_fast_association_is_explicit_and_boolean(self):
        self.assertNotIn('--fast-association',models.launch_command(self.profile,self.args))
        self.profile['tracking']={'fast_association':True}
        self.assertIn('--fast-association',models.launch_command(models.validate_profile(self.profile),self.args))
        for invalid in ('yes',1,None):
            self.profile['tracking']={'fast_association':invalid}
            with self.assertRaises(ValueError):models.validate_profile(self.profile)

    def test_size_based_lead_belongs_to_tracking_and_uses_model_labels(self):
        self.profile['labels']=['head','body']
        self.profile['targets']=[{'label':'head','y_percent':50}]
        self.profile['tracking']={'lead_body_ms':60,'lead_head_ms':40,'lead_max_ms':150}
        self.args.profile='delta-force'
        self.args.mode='hidg'
        command=models.launch_command(models.validate_profile(self.profile),self.args)
        self.assertEqual(command[command.index('--tracking-lead')+1],'60 40 150 1 0')
        self.assertNotIn('--ballistics-slot0',command)
        self.profile['tracking']['lead_max_ms']=0
        command=models.launch_command(self.profile,self.args)
        self.assertEqual(command[command.index('--tracking-lead')+1],'60 40 0 1 0')
        for invalid in (-1,1001,True):
            self.profile['tracking']['lead_max_ms']=invalid
            with self.assertRaises(ValueError):models.validate_profile(self.profile)

    def test_lead_classes_and_valorant_click_bursts(self):
        self.profile['labels']=['ct_head','ct_body','t_head','t_body']
        self.profile['targets']=[{'label':'t_head','y_percent':50}]
        self.profile['tracking']={'lead_body_ms':60,'lead_head_ms':40,'lead_max_ms':150}
        self.args.mode='hidg'
        self.args.profile='cs2'
        cmd=models.launch_command(models.validate_profile(self.profile),self.args)
        self.assertEqual(cmd[cmd.index('--tracking-lead')+1],'60 40 150 1 0 3 2')
        self.assertNotIn('--auto-fire-burst',cmd)
        self.profile['labels']=['body','orb']
        self.profile['targets']=[{'label':'body','y_percent':50}]
        self.profile['auto_fire']={'enabled':True,'burst_wait_ms':400}
        self.args.profile='valorant'
        cmd=models.launch_command(models.validate_profile(self.profile),self.args)
        self.assertEqual(cmd[cmd.index('--tracking-lead')+1],'60 0 150 0 -1')
        self.assertEqual(cmd[cmd.index('--auto-fire-burst')+1],'100 400')
        for invalid in (-1,5001,True,30.5):
            self.profile['auto_fire']['burst_wait_ms']=invalid
            with self.assertRaises(ValueError):models.validate_profile(self.profile)

    def test_middle_hip_toggle_uses_enemy_classes_without_auto_fire(self):
        self.profile['tracking']={'middle_hip_toggle':True}
        self.profile['auto_fire']={'enabled':False}
        self.profile['labels']=['ct_head','ct_body','t_head','t_body','orb']
        self.profile['targets']=[{'label':label,'y_percent':50} for label in ('t_head','t_body','orb')]
        self.args.mode='hidg'
        command=models.launch_command(models.validate_profile(self.profile),self.args)
        self.assertIn('--middle-hip-toggle',command)
        self.assertNotIn('--auto-fire',command)
        self.assertEqual(command[command.index('--auto-fire-classes')+1],'2,3')
        self.args.mode='sim'
        self.assertNotIn('--middle-hip-toggle',models.launch_command(self.profile,self.args))
        self.profile['tracking']['middle_hip_toggle']=1
        with self.assertRaises(ValueError):models.validate_profile(self.profile)

    def test_auto_fire_hip_switch_keeps_the_master_and_ads_settings(self):
        self.args.mode='hidg'
        self.profile['auto_fire']={'enabled':True,'hip_enabled':False}
        command=models.launch_command(models.validate_profile(self.profile),self.args)
        self.assertIn('--auto-fire',command)
        self.assertIn('--auto-fire-no-hip',command)
        self.profile['auto_fire']={'enabled':True}
        self.assertNotIn('--auto-fire-no-hip',models.launch_command(self.profile,self.args))
        self.profile['auto_fire']['hip_enabled']=1
        with self.assertRaises(ValueError):models.validate_profile(self.profile)

    def test_apex_legacy_enemy_label_supports_middle_tracking(self):
        self.profile['labels']=['enemy','teammate']
        self.profile['targets']=[{'label':'enemy','y_percent':80}]
        self.profile['tracking']={'middle_hip_toggle':True}
        self.profile['auto_fire']={'enabled':True}
        self.args.mode='hidg'
        command=models.launch_command(models.validate_profile(self.profile),self.args)
        self.assertIn('--middle-hip-toggle',command)
        self.assertEqual(command[command.index('--auto-fire-classes')+1],'0')
        self.assertEqual(command[command.index('--auto-fire-body-class')+1],'0')

    def test_micro_aim_strength_is_opt_in_and_validated(self):
        self.assertNotIn('--aim-strength',models.launch_command(self.profile,self.args))
        self.profile['control']['micro_enabled']=True
        for percent in (0,50,100):
            self.profile['control']['micro_strength']=percent
            command=models.launch_command(models.validate_profile(self.profile),self.args)
            self.assertEqual(command[command.index('--aim-strength')+1],str(percent))
        for invalid in (-1,101,50.5,True):
            self.profile['control']['micro_strength']=invalid
            with self.assertRaises(ValueError):models.validate_profile(self.profile)
        self.profile['control'].update(micro_strength=35,micro_enabled=False)
        self.assertNotIn('--aim-strength',models.launch_command(models.validate_profile(self.profile),self.args))

    def test_output_contract_is_explicit_for_end_to_end(self):
        labels=['body','head','team','ai','tool','down','fyb','laotai']
        models.validate_output_shape([1,300,6],labels,'end2end')
        for shape,fmt in (([1,300,6],'raw'),([1,6,300],'end2end'),([2,300,6],'end2end'),([1,12,8400],'end2end')):
            with self.assertRaises(ValueError):models.validate_output_shape(shape,labels,fmt)
        models.validate_output_shape([1,12,8400],labels,'raw')

    def test_ads_only_and_hip_preferences_reach_native_cli(self):
        self.profile['labels']=['body','head','ai']
        self.profile['output_format']='end2end'
        self.profile['targets'].append({'label':'ai','y_percent':80,'ads_only':True})
        self.profile['control']['hip_response_scale']=.35
        command=models.launch_command(models.validate_profile(self.profile),self.args)
        self.assertEqual(command[command.index('--ads-classes')+1],'2')
        self.assertEqual(command[command.index('--output-format')+1],'end2end')
        self.assertEqual(command[command.index('--hip-response')+1],'0.35')
        self.profile['targets'][-1]['ads_only']='yes'
        with self.assertRaises(ValueError):models.validate_profile(self.profile)

    def setUp(self):
        self.profile = models.load_profile("delta-force-640")
        self.args = argparse.Namespace(mode="sim", video=None, max_frames=30, preview=False, mouse=None, passthrough=False,telemetry=None,collect=None,sample_hz=2)

    def test_label_order_changes_class_ids_without_changing_semantics(self):
        self.profile["targets"] = [{"label":"head","y_percent":50},
                                   {"label":"body","y_percent":65}]
        command = models.launch_command(self.profile, self.args)
        self.assertEqual(command[command.index("-c")+1], "1,0")
        self.profile["labels"] = ["head", "body"]
        command = models.launch_command(models.validate_profile(self.profile), self.args)
        self.assertEqual(command[command.index("-c")+1], "0,1")
        self.assertEqual(command[command.index("--target-offsets")+1], "50,65")

    def test_missing_target_label_rejected(self):
        self.profile["labels"] = ["person"]
        with self.assertRaises(ValueError):
            models.validate_profile(self.profile)

    def test_fixed_head_shift_follows_labels_and_rejects_invalid_pixels(self):
        self.profile['targets']=[{'label':'head','y_percent':50,'y_pixels':3},
                                 {'label':'body','y_percent':80}]
        command=models.launch_command(models.validate_profile(self.profile),self.args)
        self.assertEqual(command[command.index('--target-y-pixels')+1],'3,0')
        self.profile['targets'].reverse()
        command=models.launch_command(self.profile,self.args)
        self.assertEqual(command[command.index('--target-y-pixels')+1],'0,3')
        for invalid in (float('nan'),True,1081):
            self.profile['targets'][1]['y_pixels']=invalid
            with self.assertRaises(ValueError):models.validate_profile(self.profile)

    def test_head_size_gate_keeps_class_order_and_validates_height(self):
        self.profile['targets']=[{'label':'head','y_percent':50,'y_pixels':3,'y_pixels_min_height':12},
                                 {'label':'body','y_percent':80}]
        command=models.launch_command(models.validate_profile(self.profile),self.args)
        self.assertEqual(command[command.index('--target-y-min-height')+1],'12,0')
        self.profile['targets'].reverse()
        command=models.launch_command(self.profile,self.args)
        self.assertEqual(command[command.index('--target-y-min-height')+1],'0,12')
        for invalid in (-1,float('nan'),True,1081):
            self.profile['targets'][1]['y_pixels_min_height']=invalid
            with self.assertRaises(ValueError):models.validate_profile(self.profile)

    def test_nonfinite_threshold_rejected(self):
        self.profile["confidence"] = float("nan")
        with self.assertRaises(ValueError):
            models.validate_profile(self.profile)

    def test_video_cannot_send_hid(self):
        self.args.mode = "hidg"
        self.args.video = "recording.mp4"
        with self.assertRaises(ValueError):
            models.launch_command(self.profile, self.args)

    def test_passthrough_disables_auxiliary_motion(self):
        self.args.mode="hidg"
        self.args.passthrough=True
        command=models.launch_command(self.profile,self.args)
        self.assertEqual(command[command.index("-a")+1],"n")

    def test_auto_mouse_omits_fixed_device_filter(self):
        self.args.mode="hidg"
        self.args.mouse="auto"
        self.assertNotIn("-D",models.launch_command(self.profile,self.args))

    def test_mjpeg_roi_backend_is_explicit_and_boolean(self):
        self.profile["capture"]["mjpeg_roi"]=True
        self.assertIn("--mjpeg-roi",models.launch_command(models.validate_profile(self.profile),self.args))
        self.profile["capture"]["format"]="NV12"
        self.assertNotIn("--mjpeg-roi",models.launch_command(models.validate_profile(self.profile),self.args))
        self.profile["capture"]["format"]="MJPG"
        self.profile["capture"]["mjpeg_roi"]="yes"
        with self.assertRaises(ValueError):models.validate_profile(self.profile)

    def test_416_model_supports_camera_mode_with_cuda_graph(self):
        self.profile["contract"]["input"]["shape"]=[1,3,416,416]
        self.profile["capture"].update(source="camera",format="MJPG",fps=50,width=1920,height=1080,mjpeg_roi=True,
                                       pc={"game":"delta-force","input_size":416,"crop_size":932})
        cmd=models.launch_command(models.validate_profile(self.profile),self.args)
        self.assertNotIn("--capture-source",cmd)
        self.assertEqual(cmd[cmd.index("--capture-size")+1],"1920x1080")
        self.assertIn("--mjpeg-roi",cmd)
        self.assertIn("--cuda-graph",cmd)

    def test_capture_size_is_independent_of_model_input(self):
        self.profile["capture"].update(width=2560,height=1440)
        command=models.launch_command(self.profile,self.args)
        self.assertEqual(command[command.index("--capture-size")+1],"2560x1440")

    def test_local_collection_exposes_telemetry_and_cadence(self):
        self.args.collect="dataset/session"
        self.args.telemetry="dataset/session/events"
        command=models.launch_command(self.profile,self.args)
        self.assertEqual(command[command.index("-A")+1],"0.5")
        self.assertEqual(command[command.index("-e")+1],"auto")
        self.assertIn("--telemetry",command)

    def test_any_trigger_includes_middle_button_mode(self):
        self.profile["aim_key"]="any"
        command=models.launch_command(models.validate_profile(self.profile),self.args)
        self.assertEqual(command[command.index("-k")+1],"any")

    def test_profile_is_readable_after_atomic_save(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "profile.json"
            models.atomic_json(path, self.profile)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), self.profile)

    def test_soft_control_preferences_are_explicit_and_bounded(self):
        self.profile["control"]={"response_scale":.8,"integral_cap_scale":.5,"feedforward_scale":.25}
        command=models.launch_command(models.validate_profile(self.profile),self.args)
        self.assertEqual(command[command.index("--response")+1],"0.8")
        self.assertEqual(command[command.index("--i-cap")+1],"0.5")
        self.assertEqual(command[command.index("--ff-scale")+1],"0.25")
        for key, flag, _ in models.CONTROL_SCALES:
            with self.subTest(key=key):
                self.profile["control"]={key:3,"hip_"+key:1.234}
                command=models.launch_command(models.validate_profile(self.profile),self.args)
                self.assertEqual(command[command.index("--"+flag)+1],"3")
                self.assertEqual(command[command.index("--hip-"+flag)+1],"1.234")
                for value in (-1,3.001,float("nan"),float("inf"),True):
                    self.profile["control"]={"hip_"+key:value}
                    with self.assertRaises(ValueError):models.validate_profile(self.profile)
        self.profile["control"]={"response_scale":0}
        with self.assertRaises(ValueError):models.validate_profile(self.profile)

    def test_source_tuning_slots_are_validated_independently(self):
        self.profile["source_tuning"]={
            "pc":{"delay_ms":21.0,"control":{"response_scale":1.0,"integral_cap_scale":0.15,"feedforward_scale":1.0},
                  "speed":[180,180],"ads_speed":[220,220]},
            "camera":{"delay_ms":80.4,"control":{"response_scale":0.7,"hip_response_scale":0.8,"micro_enabled":True,"micro_strength":60},
                      "speed":[208,260],"ads_speed":[286,357]},
        }
        models.validate_profile(self.profile)
        for bad in (
            "invalid",
            {"usb":{"delay_ms":20}},
            {"camera":{"delay_ms":121}},
            {"camera":{"delay_ms":-1}},
            {"camera":{"extra":1}},
            {"camera":{"speed":[200]}},
            {"camera":{"speed":[0,200]}},
            {"camera":{"ads_speed":[200.5,200]}},
            {"pc":{"control":{"response_scale":0}}},
            {"pc":{"control":{"micro_strength":101}}},
        ):
            self.profile["source_tuning"]=bad
            with self.assertRaises(ValueError):models.validate_profile(self.profile)

    def test_valorant_and_cs2_pre_fire_crouch_validation_and_cli(self):
        self.args.mode='hidg'
        self.profile['auto_fire']={'enabled':True,'observe_only':False,'crouch_before_fire':True,'crouch_lead_ms':95}
        for name in ('valorant','cs2'):
            self.args.profile=name
            cmd=models.launch_command(models.validate_profile(self.profile,name),self.args)
            self.assertEqual(cmd[cmd.index('--auto-fire-crouch')+1],'95')
        for other in ('apex','delta-force'):
            self.args.profile=other
            cmd=models.launch_command(models.validate_profile(self.profile,other),self.args)
            self.assertNotIn('--auto-fire-crouch',cmd)
        self.args.profile='valorant'
        self.profile['auto_fire']['crouch_before_fire']=False
        self.assertNotIn('--auto-fire-crouch',models.launch_command(models.validate_profile(self.profile,'valorant'),self.args))
        self.profile['auto_fire']['crouch_before_fire']=True
        self.args.mode='sim'
        self.profile['auto_fire']['observe_only']=True
        self.assertNotIn('--auto-fire-crouch',models.launch_command(models.validate_profile(self.profile,'valorant'),self.args))
        for bad in ({'crouch_before_fire':'yes'},{'crouch_lead_ms':-1},{'crouch_lead_ms':501},{'crouch_lead_ms':True},{'crouch_lead_ms':80.5}):
            self.profile['auto_fire']={'enabled':True,**bad}
            with self.assertRaises(ValueError):models.validate_profile(self.profile,'valorant')

    def test_valorant_human_motion_validation_and_cli(self):
        self.args.mode='hidg'
        self.profile['human_motion']={'enabled':True}
        self.args.profile='valorant'
        self.assertIn('--human-motion',models.launch_command(models.validate_profile(self.profile,'valorant'),self.args))
        for other in ('cs2','apex','delta-force'):
            self.args.profile=other
            self.assertNotIn('--human-motion',models.launch_command(models.validate_profile(self.profile,other),self.args))
        self.args.profile='valorant'
        self.profile['human_motion']={'enabled':False}
        self.assertNotIn('--human-motion',models.launch_command(models.validate_profile(self.profile,'valorant'),self.args))
        self.profile['human_motion']={'enabled':True}
        self.args.mode='sim'
        self.assertNotIn('--human-motion',models.launch_command(models.validate_profile(self.profile,'valorant'),self.args))
        for bad in ('yes',{'enabled':'yes'},{'enabled':1},{'enabled':True,'extra':1}):
            self.profile['human_motion']=bad
            with self.assertRaises(ValueError):models.validate_profile(self.profile,'valorant')

    def test_spray_body_validation_and_cli_for_valorant_only(self):
        self.args.mode='hidg'
        # Valorant emits --spray-body using active weapon RPM period.
        val=models.load_profile('valorant')
        val['tracking']['spray_body_enabled']=True
        val['tracking']['spray_body_shots']=4
        val['tracking']['spray_body_y_percent']=50
        self.args.profile='valorant'
        cmd=models.launch_command(models.validate_profile(val,'valorant'),self.args)
        parts=cmd[cmd.index('--spray-body')+1].split()
        self.assertEqual(parts[0],'4')
        self.assertEqual(parts[1],'50')
        self.assertAlmostEqual(float(parts[2]),60000.0/526.5,places=2)
        self.assertEqual(cmd[cmd.index('--spray-body-classes')+1],'0')
        self.assertNotIn('--spray-head-classes',cmd)
        # Non-Valorant games do not emit --spray-body.
        for other in ('cs2','apex','delta-force'):
            prof=models.load_profile(other)
            prof.setdefault('tracking',{})['spray_body_enabled']=True
            self.args.profile=other
            self.assertNotIn('--spray-body',models.launch_command(models.validate_profile(prof,other),self.args))
        # Disabled or sim mode emits no spray-body flags.
        self.args.profile='valorant'
        val['tracking']['spray_body_enabled']=False
        self.assertNotIn('--spray-body',models.launch_command(models.validate_profile(val,'valorant'),self.args))
        val['tracking']['spray_body_enabled']=True
        val['auto_fire']['observe_only']=True
        self.args.mode='sim'
        self.assertNotIn('--spray-body',models.launch_command(models.validate_profile(val,'valorant'),self.args))
        # Reject invalid values and head-only targets when enabled.
        for bad in ({'spray_body_enabled':'yes'},{'spray_body_shots':0},{'spray_body_shots':101},
                    {'spray_body_shots':True},{'spray_body_shots':4.5},
                    {'spray_body_y_percent':-1},{'spray_body_y_percent':101}):
            p=models.load_profile('valorant')
            p['tracking'].update(bad)
            with self.assertRaises(ValueError):models.validate_profile(p,'valorant')
        no_body=models.load_profile('valorant')
        no_body['targets']=[{'label':'orb','y_percent':50}]
        no_body['tracking']['spray_body_enabled']=True
        with self.assertRaises(ValueError):models.validate_profile(no_body,'valorant')

    def test_obs_center_udp_validation_and_cli(self):
        self.profile['contract']['input']['shape']=[1,3,416,416]
        self.profile['capture'].update(source='obs',obs={'port':18805,'codec':'h264','fps':120,'cuda_graph':True})
        self.profile['source_tuning']={
            'obs':{'delay_ms':28.5,'control':{'response_scale':1.0},'speed':[254,253],'ads_speed':[254,253]},
        }
        cmd=models.launch_command(models.validate_profile(self.profile),self.args)
        self.assertEqual(cmd[cmd.index('--capture-source')+1],'obs')
        self.assertEqual(cmd[cmd.index('--obs-port')+1],'18805')
        self.assertEqual(cmd[cmd.index('--obs-codec')+1],'h264')
        self.assertEqual(cmd[cmd.index('--obs-crop-size')+1],'416')
        self.assertEqual(cmd[cmd.index('--capture-size')+1],'416x416')
        self.assertEqual(cmd[cmd.index('-f')+1],'120')
        self.assertIn('--cuda-graph',cmd)
        self.assertNotIn('--mjpeg-roi',cmd)
        self.profile['capture']['obs'].update(codec='h265',port=19001,fps=240,cuda_graph=False)
        cmd_hevc=models.launch_command(models.validate_profile(self.profile),self.args)
        self.assertEqual(cmd_hevc[cmd_hevc.index('--obs-codec')+1],'h265')
        self.assertEqual(cmd_hevc[cmd_hevc.index('--obs-port')+1],'19001')
        self.assertEqual(cmd_hevc[cmd_hevc.index('-f')+1],'240')
        self.assertNotIn('--cuda-graph',cmd_hevc)
        for bad in ({'port':True},{'port':80},{'port':70000},{'fps':0},{'fps':241},
                    {'codec':'vp9'},{'cuda_graph':'yes'},{'unknown':1}):
            self.profile['capture']['obs']=bad
            with self.assertRaises(ValueError):models.validate_profile(self.profile)


if __name__ == "__main__":
    unittest.main()
