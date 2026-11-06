'use strict';
function recoilCurve(text,shots,vertical){
 if(!text.trim())return [];
 const values=text.trim().split(/[\s,，]+/).filter(Boolean).map(Number);
 if(values.length!==shots||values.some(x=>!Number.isFinite(x)||x>10||x<(vertical?0:-10)))throw Error('逐发权重需与弹匣发数一致，纵向0～10，横向-10～10。');
 return values;
}
function recoilDefaults(profile){
 const px=profile?.calibration?.source_px_per_count??[.5163333333333333,.5245];
 return {enabled:false,observe_only:true,active_weapon:'thompson',weapons:{thompson:{name:'汤姆逊冲锋枪',rpm:900,magazine:35,vertical_multiplier:.54,horizontal_multiplier:.54,stability_multiplier:.88,base_vertical_px:0,base_horizontal_px:0,px_per_count_x:px[0],px_per_count_y:px[1],gain_x:1,gain_y:1,vertical_curve:[],horizontal_curve:[],tests:[]}}};
}
const recoilNumbers=['rpm','magazine','vertical_multiplier','horizontal_multiplier','stability_multiplier','base_vertical_px','base_horizontal_px','px_per_count_x','px_per_count_y','gain_x','gain_y'];
const recoilModes={direct:'直接下拉',reference:'弹着中心',combined:'两种同时使用'};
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
  return `裸枪基准1× · 当前纵/横倍率 ${w.vertical_multiplier} / ${w.horizontal_multiplier} · DFTTK ${baselines?.source?.data_version??''}${b&&!b.available&&!custom?' · 源曲线全0，需录入有效曲线':''}${custom?' · 使用自定义逐发权重':' · 留空权重沿用内置弹道和循环段'} · `;
 }
 return ref?`图中${ref.observed_points}发＋延续${ref.extended_points}发 · 当前倍率修正 ${(w.vertical_multiplier/ref.vertical_multiplier).toFixed(2)} / ${(w.horizontal_multiplier/ref.horizontal_multiplier).toFixed(2)} · `:'';
}
const recoilUI={
 values(overrides={}){
  const c=structuredClone(draft?.recoil??recoilDefaults(draft));
  const w=c.weapons[c.active_weapon];
  if(selected==='valorant'){
   c.mode=$('recoil_mode').value;
   if(c.mode==='combined')c.combined_direct_percent=configNumber('recoil_direct_percent');
  }
  c.enabled=$('recoil_enabled').checked;c.observe_only=$('recoil_observe').checked;
  w.linked_axes=$('recoil_linked_axes').checked;
  w.name=$('recoil_name').value.trim();if(!w.name)throw Error('请填写武器名称。');
  for(const k of recoilNumbers)w[k]=Object.hasOwn(overrides,k)?overrides[k]:configNumber('recoil_'+k);
  if(w.linked_axes)w.base_horizontal_px=w.base_vertical_px;
  w.vertical_curve=recoilCurve($('recoil_vertical_curve').value,w.magazine,true);
  w.horizontal_curve=recoilCurve($('recoil_horizontal_curve').value,w.magazine,false);
  return c;
 },
 load(){
  const c=draft?.recoil??recoilDefaults(draft),w=c.weapons[c.active_weapon];
  $('recoil_weapon').replaceChildren();
  for(const [id,weapon] of Object.entries(c.weapons)){const b=state?.recoil_baselines?.weapons?.[weapon.baseline_id];const option=element('option',weapon.name+(b&&!b.available?'（基准待补）':''));option.value=id;option.selected=id===c.active_weapon;$('recoil_weapon').append(option);}
  $('recoil_enabled').checked=c.enabled??false;$('recoil_observe').checked=c.observe_only??true;
  $('recoil_linked_axes').checked=w.linked_axes??false;$('recoil_linked_axes').disabled=!w.curve_reference&&!w.baseline_id;
  $('recoil_name').value=w.name;
  for(const k of recoilNumbers)$('recoil_'+k).value=w[k];
  $('recoil_mode_field').hidden=selected!=='valorant';
  $('recoil_mode').value=c.mode??'direct';
  $('recoil_direct_percent').value=c.combined_direct_percent??50;
  $('recoil_vertical_curve').value=(w.vertical_curve??[]).join(', ');$('recoil_horizontal_curve').value=(w.horizontal_curve??[]).join(', ');
  $('recoil_test_shots').value=w.magazine;$('recoil_test_result').textContent='';this.summary();
 },
 summary(){
  const mode=selected==='valorant'?$('recoil_mode').value:draft?.recoil?.mode;
  $('recoil_direct_percent_field').hidden=selected!=='valorant'||mode!=='combined';
  $('recoil_px_per_count_x').disabled=$('recoil_px_per_count_y').disabled=mode==='reference';
  try{const c=this.values(),w=c.weapons[c.active_weapon];$('recoil_base_horizontal_px').disabled=w.linked_axes??false;if(w.linked_axes)$('recoil_base_horizontal_px').value=w.base_vertical_px;const source=(c.mode==='reference'?'弹着中心 · 原生画面像素 · ':'')+recoilReference(w,state?.recoil_baselines);$('recoil_summary').textContent=source+`每发 ${(60000/w.rpm).toFixed(2)} ms · ${w.magazine}发补偿时长 ${(w.magazine*60/w.rpm).toFixed(2)} s · ${(w.base_vertical_px>0||(!w.linked_axes&&w.base_horizontal_px!==0))?'已填写基础幅度，仍需靶场验证':'尚未填写幅度，可填入试用值或手动输入'} · 已记录 ${(w.tests??[]).length} 轮测试`;}
  catch(e){$('recoil_summary').textContent=e.message;}
 },
 status(){
  if(!state)return;
  $('recoil_fields').disabled=busy||!draft;$('recoil_save').disabled=$('recoil_apply').disabled=busy||!draft;
  $('recoil_import').disabled=busy||!draft||selected!=='delta-force';
  const r=state.recoil_status,reasons={disabled:'已关闭',waiting_fire:'等待开镜开火',finishing_shot:'正在完成本发压枪',waiting_ads:'等待按住右键',disarmed:'辅助或标定状态未允许',timing_gap:'时序中断，松开开火后重试',magazine_complete:'本轮弹匣补偿结束',active:'压枪中',observe:'仅观察曲线'};
  const share=r?.mode==='combined'?` · 下拉 ${r.combined_direct_percent??50}%`:'';
  const mode=r?.mode?recoilModes[r.mode]+share+' · ':'';
  $('recoil_status').textContent=state.service.game!==selected?'此游戏未运行':!r?'等待运行状态':mode+(reasons[r.reason]??'等待状态')+(r.active?` · 第${r.round}发`:'');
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
  $('recoil_mode').onchange=()=>{dirty=true;this.summary();};
  for(const id of [...recoilNumbers.map(k=>'recoil_'+k),'recoil_name','recoil_enabled','recoil_observe','recoil_vertical_curve','recoil_horizontal_curve','recoil_linked_axes','recoil_direct_percent'])$(id).addEventListener('input',()=>{
   dirty=true;
   try{if(id==='recoil_enabled'&&$('recoil_enabled').checked){const c=this.values(),w=c.weapons[c.active_weapon];if(w.base_vertical_px===0&&(w.linked_axes||w.base_horizontal_px===0)){draft.recoil=recoilTrial(c);this.load();message('已填入10/10试用幅度，可直接手动调整；尚未实测。');}}}
   catch(e){message(e.message,true);}
   this.summary();
  });
  $('recoil_weapon').onchange=()=>{try{const next=$('recoil_weapon').value;draft.recoil=this.values();draft.recoil.active_weapon=next;this.load();dirty=true;}catch(e){message(e.message,true);$('recoil_weapon').value=(draft.recoil??recoilDefaults(draft)).active_weapon;}};
  $('recoil_new').onclick=()=>{try{const name=$('recoil_new_name').value.trim();if(!name)throw Error('请先填写新武器名称。');const c=this.values(),id='weapon-'+Date.now().toString(36),w=recoilDefaults(draft).weapons.thompson;w.name=name;c.weapons[id]=w;c.active_weapon=id;c.enabled=false;draft.recoil=c;this.load();dirty=true;$('recoil_new_name').value='';}catch(e){message(e.message,true);}};
  $('recoil_bare').onclick=()=>{try{const c=this.values(),w=c.weapons[c.active_weapon];w.vertical_multiplier=w.horizontal_multiplier=w.stability_multiplier=1;draft.recoil=c;this.load();dirty=true;}catch(e){message(e.message,true);}};
  $('recoil_import').onclick=()=>{if(dirty)return message('请先保存当前修改，再补齐裸枪库。',true);action('recoil_seed');};
  $('recoil_trial').onclick=()=>{try{draft.recoil=recoilTrial(this.values({base_vertical_px:10,base_horizontal_px:10,gain_x:1,gain_y:1}));this.load();dirty=true;message('已填入10/10试用幅度、横纵微调1×，保留当前枪械及开镜换算；尚未保存。');}catch(e){message(e.message,true);}};
  $('recoil_calculate').onclick=()=>this.calculate();$('recoil_save').onclick=$('save').onclick;$('recoil_apply').onclick=$('apply').onclick;
 }
};
if(typeof module!=='undefined')module.exports={recoilCurve,recoilDefaults,recoilReference,recoilTrial};
