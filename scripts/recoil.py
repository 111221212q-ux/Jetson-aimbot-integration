"""Parameterized per-shot recoil and displacement-based calibration.

Weapon-card multipliers specify relative change, not absolute recoil. A measured
native-screen displacement supplies amplitude; normalized per-shot weights
describe shape. Stability is recorded without treating it as a displacement.
"""
from copy import deepcopy
import math
import recoil_library

MAX_ROUNDS=500  # Product profile limit; one timed burst never exceeds its magazine.
MAX_WEAPONS=128  # 69 supplied weapon baselines plus independently editable user cards.
DEFAULT_DIRECT_PERCENT=50  # Equal division between mouse motion and the impact reference.
CONFIG_FIELDS={'enabled','observe_only','active_weapon','weapons','mode','combined_direct_percent'}
WEAPON_FIELDS={'name','rpm','magazine','vertical_multiplier','horizontal_multiplier',
 'stability_multiplier','base_vertical_px','base_horizontal_px','px_per_count_x',
 'px_per_count_y','gain_x','gain_y','vertical_curve','horizontal_curve','tests',
 'curve_reference','linked_axes','baseline_id'}

def num(v,lo,hi,name):
    if isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) or not lo<=v<=hi:
        raise ValueError(f'{name} 必须在 {lo}～{hi} 之间')
    return float(v)

def weapon(name='汤姆逊冲锋枪',px=(.5163333333333333,.5245)):
    return dict(name=name,rpm=900,magazine=35,vertical_multiplier=.54,
        horizontal_multiplier=.54,stability_multiplier=.88,base_vertical_px=0,
        base_horizontal_px=0,px_per_count_x=px[0],px_per_count_y=px[1],
        gain_x=1,gain_y=1,vertical_curve=[],horizontal_curve=[],tests=[])

def defaults():
    return dict(enabled=False,observe_only=True,active_weapon='thompson',weapons={'thompson':weapon()})

def validate(c):
    if not isinstance(c,dict) or set(c)-CONFIG_FIELDS:raise ValueError('压枪配置字段不合法')
    mode=c.get('mode','direct')
    if mode not in ('direct','reference','combined'):raise ValueError('压枪模式不合法')
    num(c.get('combined_direct_percent',DEFAULT_DIRECT_PERCENT),0,100,'直接下拉补偿比例')
    for key in ('enabled','observe_only'):
        if type(c.get(key,False if key=='enabled' else True)) is not bool:raise ValueError('压枪开关必须为布尔值')
    weapons=c.get('weapons',{})
    if not isinstance(weapons,dict) or not 1<=len(weapons)<=MAX_WEAPONS:raise ValueError('请保留1～128套武器配置')
    if c.get('active_weapon') not in weapons:raise ValueError('请选择已保存的武器')
    for ident,w in weapons.items():
        if not isinstance(ident,str) or not ident or len(ident)>64 or not all(x.isalnum() or x in '_-' for x in ident):raise ValueError('武器标识不合法')
        if not isinstance(w,dict) or set(w)-WEAPON_FIELDS:raise ValueError('武器参数包含未知字段')
        if not isinstance(w.get('name'),str) or not w['name'].strip() or len(w['name'])>80:raise ValueError('请填写武器名称')
        num(w.get('rpm'),1,3000,'射速 RPM')
        if type(w.get('magazine')) is not int or not 1<=w['magazine']<=MAX_ROUNDS:raise ValueError('弹匣发数必须是1～500的整数')
        for k in ('vertical_multiplier','horizontal_multiplier','stability_multiplier'):
            num(w.get(k),.001,10,k)
        for k in ('px_per_count_x','px_per_count_y'):num(w.get(k),.0001,1000,k)
        num(w.get('base_vertical_px'),0,10000,'基础纵向回弹')
        num(w.get('base_horizontal_px'),-10000,10000,'基础横向回弹')
        for k in ('gain_x','gain_y'):num(w.get(k),0,20,k)
        if type(w.get('linked_axes',False)) is not bool:raise ValueError('横纵比例开关必须为布尔值')
        if 'baseline_id' in w:recoil_library.baseline(w['baseline_id'])
        ref=w.get('curve_reference',{})
        if not isinstance(ref,dict) or set(ref)-{'vertical_multiplier','horizontal_multiplier','image_sha256','observed_points','extended_points','origin','extension'}:raise ValueError('曲线参考信息不合法')
        for k in ('vertical_multiplier','horizontal_multiplier'):num(ref.get(k,1),.001,10,'曲线参考倍率')
        if 'image_sha256' in ref and (not isinstance(ref['image_sha256'],str) or len(ref['image_sha256'])!=64 or any(c not in '0123456789abcdef' for c in ref['image_sha256'])):raise ValueError('曲线图片校验值不合法')
        for k in ('vertical_curve','horizontal_curve'):
            v=w.get(k,[])
            if not isinstance(v,list) or len(v) not in (0,w['magazine']):raise ValueError('逐发曲线需留空或与弹匣发数一致')
            for value in v:num(value,0 if k=='vertical_curve' else -10,10,k)
        history=w.get('tests',[])
        if not isinstance(history,list) or len(history)>32:raise ValueError('测试记录最多32条')
        _weapon_trajectory(w,mode!='direct')
        if mode=='combined':_weapon_trajectory(w)
    if c.get('enabled'):
        w=c['weapons'][c['active_weapon']]
        if not any(weights(w,'vertical')) and not any(weights(w,'horizontal')):
            raise ValueError('当前武器基础曲线全为0，请录入有效曲线后再启用')
        horizontal=w['base_vertical_px'] if w.get('linked_axes',False) else w['base_horizontal_px']
        if not ((w['base_vertical_px']>0 and any(weights(w,'vertical'))) or
                (horizontal!=0 and any(weights(w,'horizontal')))):
            raise ValueError('请填写压枪幅度，或点击“填入试用值”；可直接手调，无需先标定')
    return c

def merge(current,patch):
    c=deepcopy(current or defaults())
    if not isinstance(patch,dict) or set(patch)-CONFIG_FIELDS:raise ValueError('压枪修改字段不合法')
    for k,v in patch.items():
        if k=='weapons':
            if not isinstance(v,dict):raise ValueError('武器配置必须是对象')
            for ident,w in v.items():
                if not isinstance(w,dict):raise ValueError('武器参数必须是对象')
                c.setdefault('weapons',{})[ident]={**c.get('weapons',{}).get(ident,{}),**deepcopy(w)}
        else:c[k]=deepcopy(v)
    return validate(c)

def weights(w,axis):
    if w.get(axis+'_curve'):return w[axis+'_curve']
    if 'baseline_id' in w:
        return recoil_library.curves(w['baseline_id'],w['magazine'])[0 if axis=='horizontal' else 1]
    return [1.0]*w['magazine']

def multiplier(w,axis):
    return w[axis+'_multiplier']/w.get('curve_reference',{}).get(axis+'_multiplier',1)

def fit(c,measurement):
    c=deepcopy(validate(c));w=c['weapons'][c['active_weapon']]
    if not isinstance(measurement,dict) or set(measurement)-{'mode','shots','up_px','right_px'}:raise ValueError('测试数据字段不合法')
    mode=measurement.get('mode')
    if mode not in ('baseline','residual'):raise ValueError('请选择未压枪测试或压枪残差测试')
    n=measurement.get('shots')
    if type(n) is not int or not 1<=n<=w['magazine']:raise ValueError('测试发数需在当前弹匣范围内')
    up=num(measurement.get('up_px'),-10000,10000,'上飘残差')
    right=num(measurement.get('right_px'),-10000,10000,'右偏残差')
    direct_share=1
    if mode=='residual' and c.get('mode')=='combined':
        direct_share=c.get('combined_direct_percent',DEFAULT_DIRECT_PERCENT)/100
        if not direct_share:raise ValueError('直接下拉补偿为0%，请用未压枪测试计算基础回弹')
    if w.get('linked_axes',False):
        ay=multiplier(w,'vertical')*sum(weights(w,'vertical')[:n])
        ax=multiplier(w,'horizontal')*sum(weights(w,'horizontal')[:n])
        if mode=='residual':ay*=w['gain_y']*direct_share;ax*=w['gain_x']*direct_share
        norm=ax*ax+ay*ay
        if not norm:raise ValueError('本轮曲线位移为0，无法拟合幅度')
        amplitude=(w['base_vertical_px'] if mode=='residual' else 0)+(ay*up+ax*right)/norm
        if amplitude<0:raise ValueError('曲线幅度不能为负，请核对测试正负号')
        w['base_vertical_px']=w['base_horizontal_px']=float(format(amplitude,'.12g'))
    for axis,error in (() if w.get('linked_axes',False) else (('vertical',up),('horizontal',right))):
        total=sum(weights(w,axis)[:n]);denominator=multiplier(w,axis)*total
        if mode=='residual':denominator*=w['gain_y' if axis=='vertical' else 'gain_x']*direct_share
        if denominator==0:
            if error!=0:raise ValueError('该轴曲线或微调倍率为0，无法根据残差拟合')
            continue
        key='base_'+axis+'_px'
        value=(w[key] if mode=='residual' else 0)+error/denominator
        if axis=='vertical' and value<0:raise ValueError('计算出负的基础纵向回弹，请检查残差正负号和测试条件')
        w[key]=float(format(value,'.12g'))
    w['tests']=(w.get('tests',[])+[dict(measurement)])[-32:]
    return validate(c)

def _weapon_trajectory(w,reference=False):
    x=y=0.;points=[(0.,0.,0.)]
    xs,ys=weights(w,'horizontal'),weights(w,'vertical')
    scale_x=1 if reference else w['px_per_count_x']
    scale_y=1 if reference else w['px_per_count_y']
    for i in range(w['magazine']):
        base_x=w['base_vertical_px'] if w.get('linked_axes',False) else w['base_horizontal_px']
        dx=-base_x*multiplier(w,'horizontal')*w['gain_x']*xs[i]/scale_x
        dy=w['base_vertical_px']*multiplier(w,'vertical')*w['gain_y']*ys[i]/scale_y
        if max(abs(dx),abs(dy))/(60000/w['rpm'])>32767:raise ValueError('每毫秒压枪位移超出运行范围')
        x+=dx;y+=dy
        if max(abs(x),abs(y))>2147483647:raise ValueError('累计位移超出运行时整数范围')
        points.append(((i+1)*60000/w['rpm'],x,y))
    return points

def trajectory(c):
    validate(c)
    return _weapon_trajectory(c['weapons'][c['active_weapon']],c.get('mode','direct')!='direct')

def runtime(c):
    if not c or not c.get('enabled',False):return None
    points=trajectory(c);w=c['weapons'][c['active_weapon']]
    mode=c.get('mode','direct')
    header=[{'direct':'NRC1','reference':'NRC2','combined':'NRC3'}[mode],
            str(int(c.get('observe_only',True))),format(60000/w['rpm'],'.12g'),str(w['magazine'])]
    if mode=='combined':
        header.extend(format(w[key],'.12g') for key in ('px_per_count_x','px_per_count_y'))
        direct_percent=c.get('combined_direct_percent',DEFAULT_DIRECT_PERCENT)
        if direct_percent!=DEFAULT_DIRECT_PERCENT:
            header[0]='NRC4'
            header.append(format(direct_percent,'.12g'))
    return ' '.join(header+[format(v,'.12g') for _,x,y in points for v in (x,y)])
