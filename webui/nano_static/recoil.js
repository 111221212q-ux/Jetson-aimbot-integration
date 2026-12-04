'use strict';
function recoilCurve(text,shots,vertical){
 if(!text.trim())return [];
 const values=text.trim().split(/[\s,，]+/).filter(Boolean).map(Number);
 const lower=vertical?0:-10;
 if(values.length!==shots||values.some(x=>!Number.isFinite(x)||x>10||x<lower))throw Error(`逐发权重需与弹匣发数一致，范围 ${lower}～10。`);
 return values;
}
function recoilCurveValue(field,shots,vertical){
 return field.value===field.dataset.defaultCurve?[]:recoilCurve(field.value,shots,vertical);
}
function recoilDefaults(profile){
 const px=profile?.calibration?.source_px_per_count??[.5163333333333333,.5245];
 return {enabled:false,observe_only:true,active_weapon:'thompson',weapons:{thompson:{name:'汤姆逊冲锋枪',rpm:900,magazine:35,vertical_multiplier:.54,horizontal_multiplier:.54,stability_multiplier:.88,base_vertical_px:0,base_horizontal_px:0,px_per_count_x:px[0],px_per_count_y:px[1],gain_x:1,gain_y:1,vertical_curve:[],horizontal_curve:[],tests:[]}}};
}
const recoilNumbers=['rpm','magazine','vertical_multiplier','horizontal_multiplier','stability_multiplier','base_vertical_px','base_horizontal_px','px_per_count_x','px_per_count_y','gain_x','gain_y'];
const recoilAxes=['vertical','horizontal'];
const recoilCurveField=axis=>$('recoil_'+axis+'_curve');
const recoilShotField=axis=>$('recoil_shot_'+axis);
const recoilModes={direct:'直接下拉',reference:'弹着中心',combined:'两种同时使用'};
const sniperIds=['18060000007','18060000008','18060000009','18060000011'];
const sniperNames=['SV98','R93','M700','AWM'];
const ballisticDefaults={velocity_mps:0,zero_m:0,distance_m:0,body_px:0,vfov_deg:0,scale:1};
const ballisticMinimums={distance_m:[1,'固定或标定距离'],vfov_deg:[1,'开镜垂直视场'],velocity_mps:[100,'枪口初速']};
function sniperCard(w){return w.baseline_id?sniperIds.includes(w.baseline_id):sniperNames.includes(w.name.toUpperCase().replace(/[- ]/g,''));}
function apexCard(w){return w?.baseline_id?.startsWith('apex-')??false;}
function recoilTrial(config){
 const c=structuredClone(config),w=c.weapons[c.active_weapon];
 // Operator-requested manual starting point, not a measured weapon amplitude.
 Object.assign(w,{base_vertical_px:10,base_horizontal_px:10,gain_x:1,gain_y:1,linked_axes:false});
 return c;
}
function recoilReference(w,baselines){
 const ref=w.curve_reference;
 if(w.baseline_id){
  const b=baselines?.weapons?.[w.baseline_id];
  const custom=(w.vertical_curve?.length??0)>0||(w.horizontal_curve?.length??0)>0;
  const source=apexCard(w)?'APEX':'DFTTK';
  const curve=custom?'使用自定义逐发权重':b&&!b.available?(b.burst?'连发节奏已知，基础曲线待测':apexCard(w)?'仅弹道预设':'源曲线全0，需录入有效曲线'):'使用内置弹道和循环段';
  return `裸枪基准1× · 当前纵/横倍率 ${w.vertical_multiplier} / ${w.horizontal_multiplier} · ${source} ${baselines?.source?.data_version??''} · ${curve} · `;
 }
 return ref?`图中${ref.observed_points}发＋延续${ref.extended_points}发 · 当前倍率修正 ${(w.vertical_multiplier/ref.vertical_multiplier).toFixed(2)} / ${(w.horizontal_multiplier/ref.horizontal_multiplier).toFixed(2)} · `:'';
}
function recoilTiming(w,baseline){
 const b=baseline?.burst;
 if(!b)return `每发 ${(60000/w.rpm).toFixed(2)} ms · ${w.magazine}发补偿时长 ${(w.magazine*60/w.rpm).toFixed(2)} s`;
 const scale=baseline.rpm/w.rpm;
 const gap=`${(b.gap_ms*scale).toFixed(0)}`+
   (b.charged_gap_ms?` → ${(b.charged_gap_ms*scale).toFixed(0)}`:'');
 return `${b.rounds}连发 · 组内每发 ${(60000*scale/b.shot_rpm).toFixed(2)} ms · 组间 ${gap} ms`+
   (b.charge_ms?` · 首发蓄力 ${b.charge_ms} ms`:'');
}
const recoilUI={
 curveRequest:0,
 baselines(){return selected==='apex'?state?.apex_recoil_baselines:state?.recoil_baselines;},
 updateBallisticInputs(){
  const enabled=$('ballistic_enabled').checked;
  const shared=selected==='delta-force'&&!!draft?.recoil?.shared_drop;
  const invalid=[];
  for(const [key,[minimum,label]] of Object.entries(ballisticMinimums)){
   const input=$('ballistic_'+key);
   input.min=enabled&&!(shared&&key==='velocity_mps')?minimum:0;
   if(enabled&&!input.validity.valid)invalid.push(label);
  }
  const hint=$('ballistic_setup_status');
  hint.hidden=!invalid.length;
  hint.textContent=invalid.length?`要启用下坠补偿，请检查${invalid.join('、')}。`:'';
 },
 async showCurveDefaults(w){
  const request=++this.curveRequest,magazine=Number($('recoil_magazine').value);
  const inherited=recoilAxes.map(recoilCurveField).filter(field=>!field.value.trim()||field.value===field.dataset.defaultCurve);
  const status=$('recoil_curve_status');status.textContent='';
  if(!inherited.length||!Number.isInteger(magazine)||magazine<1||magazine>500)return;
  const prior=inherited.map(field=>field.value);
  try{
   const response=await fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json','X-Nano-CSRF':token},body:JSON.stringify({action:'recoil_curve_defaults',game:selected,magazine,baseline_id:w.baseline_id})});
   const result=await response.json();if(!response.ok)throw Error(result.error??'无法读取默认曲线');
   if(request!==this.curveRequest||magazine!==Number($('recoil_magazine').value))return;
   for(const axis of recoilAxes){
    const field=recoilCurveField(axis),index=inherited.indexOf(field);
    if(index>=0&&field.value===prior[index])field.value=field.dataset.defaultCurve=result.curves[axis].join(', ');
   }
   this.showShot();
  }catch(e){if(request===this.curveRequest)status.textContent=e.message;}
 },
 showShot(){
  const magazine=Number($('recoil_magazine').value),shot=$('recoil_shot');
  const signed=apexCard(draft?.recoil?.weapons[draft.recoil.active_weapon]);
  shot.max=magazine;
  const index=Number(shot.value)-1;
  for(const axis of recoilAxes){
   const field=recoilShotField(axis);
   let weight;
   if(Number.isInteger(index)&&index>=0&&index<magazine){
    try{weight=recoilCurve(recoilCurveField(axis).value,magazine,axis==='vertical'&&!signed)[index];}catch{}
   }
   field.disabled=weight===undefined;field.value=weight??'';
  }
 },
 values(overrides={}){
  const c=structuredClone(draft?.recoil??recoilDefaults(draft));
  const w=c.weapons[c.active_weapon];
  if(selected==='delta-force')c.slots={'1':$('recoil_slot1').value||null,'2':$('recoil_slot2').value||null};
  if(selected==='valorant'){
   c.mode=$('recoil_mode').value;
   if(c.mode==='combined')c.combined_direct_percent=configNumber('recoil_direct_percent');
  }
  c.enabled=$('recoil_enabled').checked;c.observe_only=$('recoil_observe').checked;
  w.linked_axes=$('recoil_linked_axes').checked;
  w.name=$('recoil_name').value.trim();if(!w.name)throw Error('请填写武器名称。');
  if(!$('recoil_ballistics_field').hidden){
   const ballistic={enabled:$('ballistic_enabled').checked};
   this.updateBallisticInputs();
   for(const key of Object.keys(ballisticDefaults))ballistic[key]=configNumber('ballistic_'+key);
   if(selected==='delta-force'&&c.shared_drop){
    const {velocity_mps,...shared}=ballistic;
    c.shared_drop=shared;
    w.ballistics={...w.ballistics,velocity_mps};
   }else w.ballistics=ballistic;
   if(selected==='delta-force'&&sniperCard(w))w.ballistics.ads_ms=configNumber('ballistic_ads_ms');
  }
  for(const k of recoilNumbers)w[k]=Object.hasOwn(overrides,k)?overrides[k]:configNumber('recoil_'+k);
  if(w.linked_axes)w.base_horizontal_px=w.base_vertical_px;
  for(const axis of recoilAxes)w[axis+'_curve']=recoilCurveValue(recoilCurveField(axis),w.magazine,axis==='vertical'&&!apexCard(w));
  return c;
 },
 load(){
  const c=draft?.recoil??recoilDefaults(draft),w=c.weapons[c.active_weapon];
  const library=this.baselines();
  $('recoil_weapon').replaceChildren();
  for(const [id,weapon] of Object.entries(c.weapons)){const b=library?.weapons?.[weapon.baseline_id];const option=element('option',weapon.name+(b&&!b.available?(b.burst?'（曲线待测）':apexCard(weapon)?'（仅弹道）':'（基准待补）'):''));option.value=id;option.selected=id===c.active_weapon;$('recoil_weapon').append(option);}
  $('recoil_slots_field').hidden=selected!=='delta-force';
  const apex=selected==='apex';
  const shared=selected==='delta-force'?c.shared_drop:null;
  $('recoil_ballistics_field').hidden=!(apex&&apexCard(w)||selected==='delta-force'&&sniperCard(w));
  $('ballistic_heading').textContent=apex?'APEX 弹道下坠补偿':shared?'狙击枪共用下坠补偿':'狙击开镜与下坠补偿';
  $('ballistic_ads_field').hidden=apex||!sniperCard(w);
  const data=apex?library?.weapons?.[w.baseline_id]?.ballistics:null;
  const defaultVelocity=library?.weapons?.[w.baseline_id]?.velocity_mps??0;
  $('ballistic_apex_note').hidden=!data&&!shared;
  if(data)$('ballistic_apex_note').textContent=`S31 裸枪 · 初速 ${data.velocity_mps} m/s · 重力倍率 ${data.gravity_scale??'来源未列'} · 阻力系数 ${data.drag_coefficient??'来源未列'}。横向提前时间以 Flatline 为基准，开镜时按所选武器的枪口初速换算。下坠补偿使用恒速近似，启用前请填写距离与当前开镜垂直视场。`;
  if(shared)$('ballistic_apex_note').textContent=defaultVelocity?
   `枪口初速只作用于当前武器，填 0 使用裸枪初速 ${defaultVelocity} m/s。距离、视场和补偿倍率供狙击枪共用。`:
   '枪口初速只作用于当前武器。自定义卡需填写实际弹速。距离、视场和补偿倍率供狙击枪共用。';
  $('recoil_import').textContent=apex?'补齐 APEX 武器预设':'补齐三角洲裸枪武器库';
  $('recoil_shot_vertical').min=apexCard(w)?-10:0;
  const ballistic=shared??w.ballistics;
  $('ballistic_enabled').checked=ballistic?.enabled??false;
  for(const [key,value] of Object.entries(ballisticDefaults)){
   $('ballistic_'+key).value=(key==='velocity_mps'?w.ballistics:ballistic)?.[key]??value;
  }
  $('ballistic_ads_ms').value=w.ballistics?.ads_ms??300;
  this.updateBallisticInputs();
  for(const slot of ['1','2']){
   const field=$('recoil_slot'+slot),off=element('option','不压枪');off.value='';field.replaceChildren(off);
   for(const [id,weapon] of Object.entries(c.weapons)){
    const option=element('option',weapon.name);option.value=id;field.append(option);
   }
   field.value=c.slots?.[slot]??'';
  }
  $('recoil_enabled').checked=c.enabled??false;$('recoil_observe').checked=c.observe_only??true;
  $('recoil_linked_axes').checked=w.linked_axes??false;$('recoil_linked_axes').disabled=!w.curve_reference&&!w.baseline_id;
  $('recoil_name').value=w.name;
  for(const k of recoilNumbers)$('recoil_'+k).value=w[k];
  $('recoil_mode_field').hidden=selected!=='valorant';
  $('recoil_mode').value=c.mode??'direct';
  $('recoil_direct_percent').value=c.combined_direct_percent??50;
  for(const axis of recoilAxes){
   const field=recoilCurveField(axis);delete field.dataset.defaultCurve;field.value=(w[axis+'_curve']??[]).join(', ');
  }
  $('recoil_curve_reset').hidden=!w.baseline_id;
  $('recoil_shot').value=1;this.showCurveDefaults(w);
  $('recoil_test_shots').value=w.magazine;$('recoil_test_result').textContent='';this.summary();
 },
 summary(){
  this.showShot();
  const mode=selected==='valorant'?$('recoil_mode').value:draft?.recoil?.mode;
  $('recoil_direct_percent_field').hidden=selected!=='valorant'||mode!=='combined';
  $('recoil_px_per_count_x').disabled=$('recoil_px_per_count_y').disabled=mode==='reference';
  try{const c=this.values(),w=c.weapons[c.active_weapon];$('recoil_base_horizontal_px').disabled=w.linked_axes??false;if(w.linked_axes)$('recoil_base_horizontal_px').value=w.base_vertical_px;const library=this.baselines();const source=(c.mode==='reference'?'弹着中心 · 原生画面像素 · ':'')+recoilReference(w,library);$('recoil_summary').textContent=source+recoilTiming(w,library?.weapons?.[w.baseline_id])+` · ${(w.base_vertical_px>0||(!w.linked_axes&&w.base_horizontal_px!==0))?'已填写基础幅度，仍需靶场验证':'尚未填写幅度，可填入试用值或手动输入'} · 已记录 ${(w.tests??[]).length} 轮测试`;}
  catch(e){$('recoil_summary').textContent=e.message;}
 },
 status(){
  if(!state)return;
  $('recoil_fields').disabled=busy||!draft;$('recoil_save').disabled=$('recoil_apply').disabled=busy||!draft;
  $('recoil_import').disabled=busy||!draft||!['delta-force','apex'].includes(selected);
  const r=state.recoil_status,reasons={disabled:'已关闭',waiting_fire:selected==='delta-force'?'等待开火':'等待开镜开火',finishing_shot:'正在完成已开始的射击补偿',charging:'正在等待首发蓄力',waiting_ads:selected==='delta-force'?'等待开镜或中键腰射辅助（有效画面）':'等待按住右键',waiting_slot_release:'已切枪，等待松开开火',disarmed:'辅助或标定状态未允许',timing_gap:'时序中断，松开开火后重试',magazine_complete:'本轮弹匣补偿结束',active:'压枪中',observe:'仅观察曲线'};
  const share=r?.mode==='combined'?` · 下拉 ${r.combined_direct_percent??50}%`:'';
  const slot=r?.weapon_slot?`${r.weapon_slot} 号枪 · `:'';
  const mode=r?.mode?slot+recoilModes[r.mode]+share+' · ':'';
  $('recoil_status').textContent=state.service.game!==selected?'此游戏未运行':!r?'等待运行状态':mode+(reasons[r.reason]??'等待状态')+(r.active?` · 第${r.round}发`:'');
  const ballistic=state.service.game===selected?r?.ballistics:null;
  $('ballistic_status').textContent=ballistic?(ballistic.distance_m>0?
   `运行中 · ${ballistic.distance_m.toFixed(0)} m · 上抬 ${ballistic.lift_px.toFixed(1)} px`:
   '运行中 · 等待开镜目标和距离'):'当前槽位未启用下坠补偿';
 },
 async calculate(){
  if(busy||!draft)return;
  try{
   const c=this.values();busy=true;renderStatus();
   const response=await fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json','X-Nano-CSRF':token},body:JSON.stringify({action:'recoil_fit',game:selected,recoil:c,measurement:{mode:$('recoil_test_mode').value,shots:configNumber('recoil_test_shots'),up_px:configNumber('recoil_test_up'),right_px:configNumber('recoil_test_right')}})});
   const result=await response.json();if(!response.ok)throw Error(result.error??'测试计算失败');
   draft.recoil=result.recoil;this.load();dirty=true;$('recoil_test_result').textContent='已根据本轮数据计算，尚未保存。请检查基础回弹值，再保存并应用。';
  }catch(e){message(e.message,true);}finally{busy=false;renderStatus();}
 },
 init(){
  const currentWeapon=()=>{const c=draft?.recoil??recoilDefaults(draft);return c.weapons[c.active_weapon];};
  $('recoil_magazine').onchange=()=>{this.showCurveDefaults(currentWeapon());this.showShot();};
  $('recoil_shot').oninput=()=>this.showShot();
  for(const axis of recoilAxes)recoilShotField(axis).onchange=()=>{
   const input=recoilShotField(axis);
   if(!input.reportValidity())return;
   const index=configNumber('recoil_shot')-1,magazine=configNumber('recoil_magazine');
   const field=recoilCurveField(axis),curve=recoilCurve(field.value,magazine,axis==='vertical'&&!apexCard(currentWeapon()));
   if(!Number.isInteger(index)||index<0||index>=curve.length)return;
   curve[index]=input.valueAsNumber;field.value=curve.join(', ');
   dirty=true;this.summary();
  };
  $('recoil_curve_reset').onclick=()=>{
   for(const axis of recoilAxes)recoilCurveField(axis).value='';
   dirty=true;this.showCurveDefaults(currentWeapon());this.summary();
  };
  for(const id of ['ballistic_enabled','ballistic_ads_ms',...Object.keys(ballisticDefaults).map(key=>'ballistic_'+key)])$(id).oninput=()=>{
   dirty=true;this.updateBallisticInputs();
  };
  $('recoil_slot1').onchange=$('recoil_slot2').onchange=()=>dirty=true;
  $('recoil_mode').onchange=()=>{dirty=true;this.summary();};
  for(const id of [...recoilNumbers.map(k=>'recoil_'+k),'recoil_name','recoil_enabled','recoil_observe','recoil_vertical_curve','recoil_horizontal_curve','recoil_linked_axes','recoil_direct_percent'])$(id).addEventListener('input',()=>{
   dirty=true;
   try{if(id==='recoil_enabled'&&$('recoil_enabled').checked){const c=this.values(),w=c.weapons[c.active_weapon];if(w.base_vertical_px===0&&(w.linked_axes||w.base_horizontal_px===0)){draft.recoil=recoilTrial(c);this.load();message('已填入10/10试用幅度，可直接手动调整；尚未实测。');}}}
   catch(e){message(e.message,true);}
   this.summary();
  });
  $('recoil_weapon').onchange=()=>{try{const next=$('recoil_weapon').value;draft.recoil=this.values();draft.recoil.active_weapon=next;const w=draft.recoil.weapons[next];if(apexCard(w)&&this.baselines()?.weapons?.[w.baseline_id]?.available===false&&!w.vertical_curve?.length&&!w.horizontal_curve?.length)draft.recoil.enabled=false;this.load();dirty=true;}catch(e){message(e.message,true);$('recoil_weapon').value=(draft.recoil??recoilDefaults(draft)).active_weapon;}};
  $('recoil_new').onclick=()=>{try{const name=$('recoil_new_name').value.trim();if(!name)throw Error('请先填写新武器名称。');const c=this.values(),id='weapon-'+Date.now().toString(36),w=recoilDefaults(draft).weapons.thompson;w.name=name;c.weapons[id]=w;c.active_weapon=id;c.enabled=false;draft.recoil=c;this.load();dirty=true;$('recoil_new_name').value='';}catch(e){message(e.message,true);}};
  $('recoil_bare').onclick=()=>{try{const c=this.values(),w=c.weapons[c.active_weapon];w.vertical_multiplier=w.horizontal_multiplier=w.stability_multiplier=1;draft.recoil=c;this.load();dirty=true;}catch(e){message(e.message,true);}};
  $('recoil_import').onclick=()=>{if(dirty)return message('请先保存当前修改，再补齐裸枪库。',true);action('recoil_seed');};
  $('recoil_trial').onclick=()=>{try{draft.recoil=recoilTrial(this.values({base_vertical_px:10,base_horizontal_px:10,gain_x:1,gain_y:1}));this.load();dirty=true;message('已填入10/10试用幅度、横纵微调1×，保留当前枪械及开镜换算；尚未保存。');}catch(e){message(e.message,true);}};
  $('recoil_calculate').onclick=()=>this.calculate();$('recoil_save').onclick=$('save').onclick;$('recoil_apply').onclick=$('apply').onclick;
 }
};
if(typeof module!=='undefined')module.exports={recoilCurve,recoilCurveValue,recoilDefaults,recoilReference,recoilTrial};
