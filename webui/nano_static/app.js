'use strict';
// Save operator edits independently of externally updated calibration/settings.
function changedFields(before,after){
 const patch={};
 for(const [key,value] of Object.entries(after)){
  const previous=before?.[key];
  if(value&&typeof value==='object'&&!Array.isArray(value)){
   const nested=changedFields(previous,value);if(Object.keys(nested).length)patch[key]=nested;
  }else if(JSON.stringify(previous)!==JSON.stringify(value))patch[key]=value;
 }
 return patch;
}
let baseline=null;
const $=id=>document.getElementById(id);let state=null,selected='delta-force',draft=null,dirty=false,busy=false;
let poweroffPending=false;
const token=document.querySelector('meta[name=csrf]').content;
const controlScaleMax=3;
const pidGains=[['p_scale','P 比例倍率',1],['i_scale','I 积分倍率',1],['d_scale','D 微分倍率',0]];
const pidGainIds=pidGains.flatMap(([key])=>[key,'hip_'+key]);
const controlGrid=$('response').closest('.fields');
const hipFields=[['hip_response','不开镜响应系数',0.01],['hip_icap','不开镜积分上限',0],['hip_feedforward','不开镜速度前馈',0]];
for(const [id,text,min] of [...hipFields,...pidGains.flatMap(([key,text])=>[[key,'开镜'+text,0],['hip_'+key,'不开镜'+text,0]])]){
 const label=element('label',text),input=element('input');
 Object.assign(input,{id,type:'number',min,max:controlScaleMax,step:'any'});
 label.append(input);controlGrid.append(label);
}
const fastLabel=document.createElement('label');fastLabel.className='toggle';fastLabel.textContent='高速单目标恢复';const fastToggle=document.createElement('input');fastToggle.type='checkbox';fastToggle.id='fast_association';fastToggle.onchange=()=>dirty=true;fastLabel.append(fastToggle);$('model_variant').parentElement.after(fastLabel);
const hipToggleLabel=element('label','中键切换不开镜持续追踪','toggle');
const hipToggle=element('input');hipToggle.type='checkbox';hipToggle.id='middle_hip_toggle';
hipToggle.onchange=()=>{dirty=true;renderAimKey();};hipToggleLabel.append(hipToggle);fastLabel.after(hipToggleLabel);
const targetNames={head:'头部 (head)',body:'身体 (body)',ct_head:'CT 头部 (ct_head)',ct_body:'CT 身体 (ct_body)',t_head:'T 头部 (t_head)',t_body:'T 身体 (t_body)',orb:'技能球 (orb)'};
const trackingLeadIds=['lead_body_ms','lead_head_ms','lead_max_ms'];
const fieldIds=['capture_source','pc_max_age','fov','confidence','aim_key','preprocess','response','icap','feedforward','hip_response','hip_icap','hip_feedforward','delay_ms','speed_x','speed_y','ads_x','ads_y','auto_fire_confidence','auto_fire_inset','auto_fire_body_scale','auto_fire_frames',...pidGainIds];
function message(text,error=false){$('notice').textContent=text;$('notice').classList.toggle('error',error);}
function element(tag,text,className){const node=document.createElement(tag);if(text!==undefined)node.textContent=text;if(className)node.className=className;return node;}
function current(){return state?.games.find(game=>game.id===selected);}
function targets(){const container=$('targets');container.replaceChildren();if(!draft)return;
 draft.targets.forEach((target,index)=>{const row=element('div',undefined,'target');const title=element('div',undefined,'target-title');const select=element('select');select.setAttribute('aria-label','目标类别 '+(index+1));draft.labels.forEach(label=>{const option=element('option',targetNames[label]??label);option.value=label;option.selected=label===target.label;select.append(option);});select.onchange=()=>{target.label=select.value;dirty=true;};title.append(select);const adsLabel=element('label','仅开镜');const adsInput=element('input');adsInput.type='checkbox';adsInput.checked=target.ads_only??false;adsInput.onchange=()=>{target.ads_only=adsInput.checked;dirty=true;};adsLabel.append(adsInput);title.append(adsLabel);
 const controls=element('div',undefined,'target-controls');for(const [text,change] of [['↑',-1],['↓',1],['移除',0]]){const b=element('button',text,'quiet');b.type='button';b.disabled=change===-1&&index===0||change===1&&index===draft.targets.length-1||change===0&&draft.targets.length===1;b.onclick=()=>{if(!change)draft.targets.splice(index,1);else [draft.targets[index],draft.targets[index+change]]=[draft.targets[index+change],draft.targets[index]];dirty=true;targets();};controls.append(b);}title.append(controls);row.append(title);
 const fields=element('div',undefined,'target-fields');for(const [key,name,min,max] of [['y_percent','顶部百分比',0,100],['min_height_px','最小追踪像素高度 / px',0,2160]]){const label=element('label',name),input=element('input');Object.assign(input,{type:'number',min,max,step:1,value:target[key]??0});input.oninput=()=>{target[key]=Number(input.value);dirty=true;};label.append(input);fields.append(label);}row.append(fields);container.append(row);});
 if(draft.targets.length<draft.labels.length){const add=element('button','＋ 添加目标类别','quiet');add.onclick=()=>{const label=draft.labels.find(name=>!draft.targets.some(target=>target.label===name));draft.targets.push({label,y_percent:50});dirty=true;targets();};container.append(add);}}
function loadTracking(){
 hipToggleLabel.style.display=['valorant','cs2','apex'].includes(selected)?'':'none';
 hipToggle.checked=draft?.tracking?.middle_hip_toggle??false;
 hipToggle.disabled=!draft;
 $('tracking_lead_field').hidden=false;
 for(const id of trackingLeadIds){$(id).value=draft?.tracking?.[id]??0;$(id).disabled=!draft;}
 renderAimKey();
}
function trackingValues(){
 const values={middle_hip_toggle:hipToggle.checked,fast_association:$('fast_association').checked};
 for(const id of trackingLeadIds)values[id]=configNumber(id);
 return values;
}
function renderTrackingLead(){
 const p=state.service.game===selected?state.pipeline:null,m=p?.tracking_lead;
 $('tracking_lead_status').textContent=m?`框高 ${m.height_px.toFixed(1)} px · 横移 ${m.speed_px_s.toFixed(0)} px/s · 提前 ${m.horizon_ms.toFixed(0)} ms · 横向偏移 ${m.offset_px.toFixed(1)} px`:
  p?.tracking_lead_enabled?'等待开镜并跟踪目标':'横向提前量未启用';
}
function renderAimKey(){
 $('aim_key').querySelector('option[value="any"]').textContent=hipToggle.checked?'左 / 右键任一':'左 / 右 / 中键任一';
}
function loadMicroAim(){
 $('micro_enabled').checked=draft?.control?.micro_enabled??false;
 $('micro_enabled').disabled=!draft;
 $('micro_strength').value=draft?.control?.micro_strength??50;
 $('micro_strength').disabled=!draft||!$('micro_enabled').checked;
}
function loadAutoFlash(){
 const flash=draft?.auto_flash??{};
 $('auto_flash_panel').hidden=selected!=='delta-force';
 $('auto_flash_enabled').checked=flash.enabled??false;
 $('auto_flash_height').value=flash.min_height_px??150;
 $('auto_flash_frames').value=flash.confirm_frames??2;
}
function loadAutoFire(){const a=draft?.auto_fire??{};$('auto_fire_enabled').checked=a.enabled??false;$('auto_fire_hip').checked=a.hip_enabled??true;$('auto_fire_observe').checked=a.observe_only??true;$('auto_fire_ai').checked=a.allow_ai??false;$('auto_fire_confidence').value=a.min_confidence??.7;$('auto_fire_inset').value=a.inset??.1;$('auto_fire_body_scale').value=a.body_scale??1;$('auto_fire_frames').value=a.confirm_frames??2;$('burst_wait_field').hidden=selected!=='valorant'&&selected!=='cs2';$('burst_wait_ms').value=a.burst_wait_ms??(selected==='cs2'?400:300);$('burst_wait_hint').textContent=selected==='cs2'?'每轮随机 1～2 次点击。轮内间隔 100 ms。':'每轮随机 1～3 次点击。轮内节奏参考当前武器卡的射速。';}
function modelSide(){
 const variant=current()?.variants?.find(v=>v.id===$('model_variant').value);
 return variant?.shape?.[2]??draft?.contract?.input?.shape?.[2];
}
function captureHint(reset=false){
 const v=current()?.variants?.find(v=>v.id===$('model_variant').value),pc=draft?.capture?.pc;
 const size=modelSide()??640;
 const cropSelect=$('pc_crop_size');
 const choices=size===640?['640','1280']:selected==='apex'&&size===416?['416','932']:[];
 for(const option of cropSelect.options)option.disabled=option.hidden=!choices.includes(option.value);
 const preferred=reset?String(pc?.crop_size??''):cropSelect.value;
 const fallback=String(v?.crop_size??size);
 cropSelect.value=choices.includes(preferred)?preferred:choices.includes(fallback)?fallback:choices[0]??'';
 const selectable=choices.length>0&&$('capture_source').value==='pc';
 $('pc_crop_field').style.display=selectable?'':'none';
 cropSelect.disabled=!selectable;
 const crop=selectable?Number(cropSelect.value):v?.crop_size??pc?.crop_size??size;
 $('pc_geometry_hint').textContent=`电脑抓屏仅在游戏处于前台、2560×1440全屏时发送。中央${crop}×${crop}裁剪`+(size===crop?'，原像素无损传输。':`，显卡等比缩放到${size}×${size}，缩放后画面无损传输。`);
}
function load(){const game=current();draft=game?.profile?structuredClone(game.profile):null;dirty=false;$('title').textContent=game?.name??'Nano';$('subtitle').textContent=game?.subtitle??'';$('model_variant').onchange=()=>{dirty=true;const v=current()?.variants?.find(v=>v.id===$('model_variant').value);if(v?.input_size===416){$('capture_source').value='pc';$('preprocess').value='crop';}captureHint();};for(const id of fieldIds)$(id).disabled=!draft;
 if(draft){$('fast_association').checked=draft.tracking?.fast_association??false;$('model_variant').replaceChildren();for(const v of game.variants??[]){const option=element('option',(v.shape?.slice(2).join(' × ')||'模型')+' · '+v.id);option.value=v.id;option.selected=v.engine===draft.engine;$('model_variant').append(option);}const c=draft.control??{};const values={capture_source:draft.capture?.source??'camera',pc_max_age:draft.capture?.pc?.max_frame_age_ms??40,fov:draft.fov,confidence:draft.confidence,aim_key:draft.aim_key??'any',preprocess:draft.preprocess,response:c.response_scale??1,icap:c.integral_cap_scale??1,feedforward:c.feedforward_scale??1,hip_response:c.hip_response_scale??c.response_scale??1,hip_icap:c.hip_integral_cap_scale??c.integral_cap_scale??1,hip_feedforward:c.hip_feedforward_scale??c.feedforward_scale??1,delay_ms:draft.delay_ms,speed_x:draft.speed[0],speed_y:draft.speed[1],ads_x:draft.ads_speed[0],ads_y:draft.ads_speed[1]};for(const [id,value]of Object.entries(values))$(id).value=value;
 for(const [key,,base] of pidGains){$(key).value=c[key]??base;$('hip_'+key).value=c['hip_'+key]??base;}
 const shape=draft.contract?.input?.shape;$('model-size').textContent=shape?shape.slice(2).join(' × '):'未就绪';$('model-description').textContent=(draft.model_source?.description??draft.engine);$('calibration').textContent=draft.calibration?.scene?'已记录标定场景：'+draft.calibration.scene:'此游戏的灵敏度与延迟尚待实际标定。';
 }else{$('model-size').textContent='准备中';$('model-description').textContent='该游戏的模型正在准备，完成后可配置并切换。';$('calibration').textContent='';}captureHint(true);loadTracking();loadMicroAim();loadAutoFire();loadAutoFlash();recoilUI.load();targets();baseline=draft?structuredClone(formValues()):null;renderStatus();}
const fanLabels={quiet:'静音温控',cool:'散热温控',full:'全速'};
let fanChoice=null;
let stateRevision=0;
function renderFanStatus(){
 const fan=state?.fan,select=$('fan-mode');
 const profiles=(fan?.profiles??[]).filter(mode=>Object.hasOwn(fanLabels,mode));
 if(!profiles.includes(fanChoice)||fanChoice===fan?.profile)fanChoice=null;
 const value=fanChoice??fan?.profile??'';
 const choices=['',...profiles];
 if(choices.join('|')!==Array.from(select.options,option=>option.value).join('|')){
  select.replaceChildren(...choices.map(mode=>new Option(fanLabels[mode]??(profiles.length?'选择风扇模式':'设备不支持'),mode)));
 }
 select.value=profiles.includes(value)?value:'';
 select.disabled=busy||!profiles.length;
 $('fan-apply').disabled=busy||!fanChoice;
 const current=fan?.profile?(fanLabels[fan.profile]??fan.profile):'未读到运行模式';
 $('fan-status').textContent=profiles.length?current+(fan.rpm==null?'':` · ${fan.rpm} RPM`):'设备未提供风扇配置';
}
function renderStatus(){if(!state)return;renderFanStatus();$('poweroff').disabled=busy;$('games').replaceChildren();for(const game of state.games){const b=element('button',game.name,game.id===selected?'active':'');b.append(element('small',game.ready?game.subtitle:'模型准备中'));b.onclick=()=>{if(poweroffPending||dirty&&!confirm('放弃当前未保存的修改？'))return;selected=game.id;message('');load();};$('games').append(b);}
 const run=state.service,active=state.games.find(game=>game.id===run.game);$('connection').textContent='● Nano 已连接';$('run-state').textContent=run.running?(run.assistance?'辅助已开启':'纯鼠标透传'):'服务已停止';$('runtime-description').textContent=run.running?'正在运行：'+(active?.name??'命令行实例')+' · PID '+run.pid:'选择游戏后启动服务';$('pass').textContent=run.assistance?'切为纯透传':'开启辅助';$('pass').disabled=busy||!run.running;$('stop').disabled=busy||!run.running;$('switch').disabled=busy||!current()?.ready;$('switch').textContent=run.running&&run.game===selected?'重启此游戏':'切换到此游戏';$('save').disabled=$('apply').disabled=$('auto_fire_save').disabled=$('auto_fire_apply').disabled=busy||!draft;
 $('auto_flash_fields').disabled=$('auto_flash_save').disabled=$('auto_flash_apply').disabled=busy||!draft;
 recoilUI.status();renderTrackingLead();const af=state.auto_fire;const reasons={burst_pause:'点射间隔或等待准星回落',ads_settling:'等待开镜完成',ballistic_range:'等待狙击测距',disabled:'已关闭',disarmed:current()?.profile?.tracking?.middle_hip_toggle&&current()?.profile?.auto_fire?.hip_enabled!==false?'等待右键或开启中键追踪':'等待按住右键',no_target:'等待目标',stale:'画面已过期',class:'目标类别未允许',confidence:'置信度不足',alignment:'准星未到位',confirming:'确认中',ready:af?.observe_only?'仅观察：满足开火条件':af?.busy?'等待输出':af?.accepted?'自动开火中':'请求开火'};$('auto_fire_status').textContent=run.game!==selected?'此游戏未运行':!af?'等待服务状态':af.busy&&af.accepted&&!af.requested?'等待释放自动按键':reasons[af.reason]??'等待状态';$('auto_fire_fields').disabled=busy||!draft;
 const p=state.pipeline;const t=state.telemetry;$('fps').textContent=p?`${p.input_fps.toFixed(0)} / ${p.inference_fps.toFixed(0)}`:state.fps??'—';$('source_status').textContent=p?.source==='pc'?(p.connected?`电脑已连接 · ${p.native_roi_size??640}→${p.input_size??640} · 画面到检测结果 P50 ${p.source_age_ms_p50.toFixed(1)} ms / P95 ${p.source_age_ms_p95.toFixed(1)} ms`:'等待前台游戏 · 需2560×1440全屏'):'当前使用采集卡';$('gpu').textContent=t.gpu==null?'—':t.gpu+'%';$('cpu').textContent=t.cpu==null?'—':t.cpu+'%';$('memory').textContent=t.memory?`${t.memory.used} / ${t.memory.total} GB`:'—';$('temperature').textContent=t.temperature==null?'—':t.temperature.toFixed(1)+'°C';$('mouse-detail').textContent=state.mouse.detail;$('synapse').textContent=state.mouse.identity_changed?'雷蛇身份已设置 · 协议待适配':'雷云协议待适配';$('logs').textContent=state.logs.join('\n');$('updated').textContent='更新于 '+new Date().toLocaleTimeString();}
function configNumber(id){
 const input=$(id);
 if(id==='auto_fire_frames'){
  const n=input.valueAsNumber;
  if(!Number.isInteger(n)||n<1||n>10){input.focus();throw Error('连续确认帧数必须是1～10之间的整数。');}
  return n;
 }
 if(input.value.trim()===''||!input.checkValidity()){
  input.focus();const label=input.closest('label')?.firstChild?.textContent?.trim()||'数值';
  throw Error('请检查“'+label+'”的填写范围。');
 }
 return Number(input.value);
}
function formValues(){const value=configNumber;return {...(selected==='delta-force'?{auto_flash:{enabled:$('auto_flash_enabled').checked,min_height_px:value('auto_flash_height'),confirm_frames:value('auto_flash_frames')}}:{}),recoil:recoilUI.values(),capture:{source:$('capture_source').value,pc:{max_frame_age_ms:value('pc_max_age'),...(!$('pc_crop_size').disabled?{crop_size:Number($('pc_crop_size').value)}:modelSide()===640?{crop_size:640}:{})}},auto_fire:{enabled:$('auto_fire_enabled').checked,hip_enabled:$('auto_fire_hip').checked,observe_only:$('auto_fire_observe').checked,allow_ai:$('auto_fire_ai').checked,min_confidence:value('auto_fire_confidence'),inset:value('auto_fire_inset'),body_scale:value('auto_fire_body_scale'),confirm_frames:value('auto_fire_frames'),...((selected==='valorant'||selected==='cs2')?{burst_wait_ms:value('burst_wait_ms')}:{})},tracking:trackingValues(),model_variant:$('model_variant').value||selected,fov:value('fov'),confidence:value('confidence'),aim_key:$('aim_key').value,preprocess:$('preprocess').value,delay_ms:value('delay_ms'),speed:[value('speed_x'),value('speed_y')],ads_speed:[value('ads_x'),value('ads_y')],control:{...Object.fromEntries(pidGainIds.map(id=>[id,value(id)])),micro_enabled:$('micro_enabled').checked,micro_strength:$('micro_enabled').checked?value('micro_strength'):(draft.control?.micro_strength??50),response_scale:value('response'),integral_cap_scale:value('icap'),feedforward_scale:value('feedforward'),hip_response_scale:value('hip_response'),hip_integral_cap_scale:value('hip_icap'),hip_feedforward_scale:value('hip_feedforward')},targets:draft.targets};}
function changes(){return changedFields(baseline,formValues());}
async function refresh(){if(poweroffPending)return;const revision=stateRevision;try{const response=await fetch('/api/state');if(!response.ok)throw Error('读取设备失败');const next=await response.json();if(poweroffPending||revision!==stateRevision)return;state=next;if($('notice').textContent==='Failed to fetch'||$('notice').textContent==='读取设备失败')message('');if(!dirty&&(!draft||JSON.stringify(current()?.profile)!==JSON.stringify(draft)))load();else renderStatus();}catch(error){if(poweroffPending||revision!==stateRevision)return;$('connection').textContent='连接已断开';message(error.message,true);}}
async function action(action,extra={}){if(busy)return;busy=true;stateRevision++;renderStatus();try{const response=await fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json','X-Nano-CSRF':token},body:JSON.stringify({action,game:selected,...extra})});const result=await response.json();if(!response.ok)throw Error(result.error??'操作失败');
 if(action==='fan_profile'){
  state.fan=result.fan;fanChoice=null;
  message('风扇模式已应用：'+fanLabels[result.fan.profile]);return;
 }
 dirty=false;
 if(action==='poweroff'){
  poweroffPending=true;$('connection').textContent='Nano 正在关机';message('关机请求已受理，控制台和鼠标透传即将断开。');return;
 }
 message(action==='save'?'配置已保存':'操作已完成');await refresh();load();}catch(error){message(error.message,true);}finally{if(!poweroffPending){busy=false;renderStatus();}}}
for(const id of fieldIds)$(id).addEventListener('input',()=>dirty=true);
for(const id of trackingLeadIds)$(id).oninput=()=>dirty=true;
$('burst_wait_ms').oninput=()=>dirty=true;
$('auto_flash_enabled').onchange=$('auto_flash_height').oninput=$('auto_flash_frames').oninput=()=>dirty=true;
for(const id of ['auto_fire_enabled','auto_fire_hip','auto_fire_observe','auto_fire_ai'])$(id).onchange=()=>dirty=true;
for(const id of ['capture_source','pc_crop_size'])$(id).addEventListener('change',()=>{dirty=true;captureHint();});$('save').onclick=()=>{try{action('save',{changes:changes()});}catch(e){message(e.message,true);}};
$('apply').onclick=()=>{try{action('apply',{changes:changes(),assistance:state.service.assistance});}catch(e){message(e.message,true);}};
$('micro_enabled').onchange=()=>{dirty=true;$('micro_strength').disabled=!$('micro_enabled').checked;};
$('micro_strength').oninput=()=>dirty=true;
$('auto_fire_save').onclick=$('save').onclick;$('auto_fire_apply').onclick=$('apply').onclick;
$('auto_flash_save').onclick=$('save').onclick;$('auto_flash_apply').onclick=$('apply').onclick;
$('switch').onclick=()=>action('switch',{assistance:state.service.running?state.service.assistance:true});$('stop').onclick=()=>action('stop');$('pass').onclick=()=>action('assistance',{enabled:!state.service.assistance});$('refresh').onclick=refresh;
$('fan-mode').onchange=event=>{fanChoice=event.target.value;renderFanStatus();};
$('fan-apply').onclick=()=>{if(fanChoice)action('fan_profile',{mode:fanChoice});};
$('poweroff').onclick=()=>{
 if(busy||!state)return;
 const warning=dirty?'\n当前有未保存的修改，关机后会丢失。':'';
 if(confirm('确定关闭 Nano？控制台和经过 Nano 的鼠标透传都会断开。'+warning))return action('poweroff',{confirm:true});
};
recoilUI.init();
window.addEventListener('beforeunload',event=>{if(dirty){event.preventDefault();event.returnValue='';}});refresh();setInterval(()=>{if(!busy)refresh();},3000);
