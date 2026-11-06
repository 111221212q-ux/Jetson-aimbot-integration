'use strict';
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm'),assert=require('node:assert/strict');
const source=fs.readFileSync(path.join(__dirname,'../../webui/nano_static/app.js'),'utf8');
const diff=vm.runInNewContext(source.slice(0,source.indexOf('const $='))+';changedFields');
const plain=x=>JSON.parse(JSON.stringify(x));
const before={delay_ms:78.2,control:{response_scale:.9,integral_cap_scale:.05},targets:[{label:'head',y_percent:30}]};
const edited=structuredClone(before);edited.control.integral_cap_scale=.1;
assert.deepEqual(plain(diff(before,edited)),{control:{integral_cap_scale:.1}});
const live={...before,delay_ms:55.3,control:{...before.control,feedforward_scale:1}};
const patch=diff(before,edited),merged={...live,...patch,control:{...live.control,...patch.control}};
assert.equal(merged.delay_ms,55.3);assert.equal(merged.control.feedforward_scale,1);
assert.equal(merged.control.integral_cap_scale,.1);
assert.deepEqual(plain(diff(before,structuredClone(before))),{});
const ordered=structuredClone(before);ordered.targets.push({label:'body',y_percent:70});
assert.deepEqual(plain(diff(before,ordered)),{targets:ordered.targets});
assert.deepEqual(plain(diff({}, {capture:{source:'pc',pc:{max_frame_age_ms:60}},auto_fire:{enabled:false}})),
    {capture:{source:'pc',pc:{max_frame_age_ms:60}},auto_fire:{enabled:false}});
const cropSelect={value:'640',options:['416','932','640','1280'].map(value=>({value}))};
const fields={pc_crop_size:cropSelect,pc_crop_field:{style:{}},pc_geometry_hint:{},
    capture_source:{value:'pc'},model_variant:{value:'apex-yolo26m-416'}};
const context={selected:'apex',draft:{capture:{pc:{crop_size:416}}},$:id=>fields[id],
    modelSide:()=>416,current:()=>({variants:[{id:'apex-yolo26m-416',crop_size:932}]})};
const hint=vm.runInNewContext(source.slice(source.indexOf('function captureHint'),source.indexOf('function load(){'))+';captureHint',context);
hint(true);
assert.equal(cropSelect.value,'416');
assert.equal(cropSelect.disabled,false);
assert.match(fields.pc_geometry_hint.textContent,/416×416裁剪，原像素/);
cropSelect.value='932';
hint();
assert.match(fields.pc_geometry_hint.textContent,/932×932裁剪，显卡等比缩放到416×416/);
context.selected='cs2';
hint();
assert.equal(cropSelect.disabled,true);
console.log('Form intent/concurrent calibration preservation/arrays/nested defaults passed');
