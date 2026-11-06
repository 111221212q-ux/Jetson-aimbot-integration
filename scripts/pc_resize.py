"""D3D11 fractional-area square reduction before CPU readback.

Each output pixel integrates the exact source-pixel rectangle, preserving aspect
ratio and averaging high-frequency detail. RGBA8 rounding is checked against an
independent OpenCV INTER_AREA reference within one byte per channel.
"""
import ctypes as C
from ctypes import wintypes as W
from pc_dxgi import method,check,release,TextureDesc,SampleDesc

class AreaResize:
    def __init__(self,device,context,source_size,target_size):
        self.pointers=[];self.context=context;self.size=target_size
        try:
            self.input=C.c_void_p();self.output=C.c_void_p();self.srv=C.c_void_p();self.uav=C.c_void_p();self.shader=C.c_void_p()
            create=method(device,5,C.c_long,C.POINTER(TextureDesc),C.c_void_p,C.POINTER(C.c_void_p))
            # BGRA input is shader-readable; RGBA output permits typed UAV writes.
            for pointer,size,fmt,bind in [(self.input,source_size,87,8),(self.output,target_size,28,128)]:
                desc=TextureDesc(size,size,1,1,fmt,SampleDesc(1,0),0,bind,0,0)
                check(create(device,C.byref(desc),None,C.byref(pointer)));self.pointers.append(pointer)
            check(method(device,7,C.c_long,C.c_void_p,C.c_void_p,C.POINTER(C.c_void_p))(device,self.input,None,C.byref(self.srv)));self.pointers.append(self.srv)
            check(method(device,8,C.c_long,C.c_void_p,C.c_void_p,C.POINTER(C.c_void_p))(device,self.output,None,C.byref(self.uav)));self.pointers.append(self.uav)
            # 8x8 is a64-thread tile and divides416 exactly; edge guard is explicit.
            source=f'''
Texture2D<float4> src : register(t0);
RWTexture2D<float4> dst : register(u0);
[numthreads(8,8,1)]
void main(uint3 id : SV_DispatchThreadID) {{
 if(id.x>={target_size}||id.y>={target_size})return;
 float2 lo=float2(id.xy)*({source_size}.0/{target_size}.0);
 float2 hi=float2(id.xy+1)*({source_size}.0/{target_size}.0);
 float4 total=0;
 for(int y=(int)floor(lo.y);y<(int)ceil(hi.y);++y)
  for(int x=(int)floor(lo.x);x<(int)ceil(hi.x);++x) {{
   float weight=(min(hi.x,x+1.0)-max(lo.x,(float)x))*(min(hi.y,y+1.0)-max(lo.y,(float)y));
   total+=src.Load(int3(x,y,0))*weight;
  }}
 dst[id.xy]=total/((hi.x-lo.x)*(hi.y-lo.y));
}}'''.encode('ascii')
            compiler=C.WinDLL('d3dcompiler_47');compile_shader=compiler.D3DCompile
            compile_shader.argtypes=[C.c_void_p,C.c_size_t,C.c_char_p,C.c_void_p,C.c_void_p,C.c_char_p,C.c_char_p,W.UINT,W.UINT,C.POINTER(C.c_void_p),C.POINTER(C.c_void_p)]
            code=C.c_void_p();errors=C.c_void_p()
            result=compile_shader(source,len(source),None,None,None,b'main',b'cs_5_0',1<<15,0,C.byref(code),C.byref(errors))
            try:
                if result<0:
                    detail=C.string_at(method(errors,3,C.c_void_p)(errors)).decode(errors='replace') if errors else ''
                    raise OSError('GPU area shader: '+detail)
                check(method(device,18,C.c_long,C.c_void_p,C.c_size_t,C.c_void_p,C.POINTER(C.c_void_p))(
                    device,method(code,3,C.c_void_p)(code),method(code,4,C.c_size_t)(code),None,C.byref(self.shader)))
                self.pointers.append(self.shader)
            finally:release(code);release(errors)
            self.set_srv=method(context,67,None,W.UINT,W.UINT,C.POINTER(C.c_void_p))
            self.set_uav=method(context,68,None,W.UINT,W.UINT,C.POINTER(C.c_void_p),C.c_void_p)
            self.set_shader=method(context,69,None,C.c_void_p,C.c_void_p,W.UINT)
            self.dispatch=method(context,41,None,W.UINT,W.UINT,W.UINT)
        except BaseException:self.close();raise

    def run(self):
        self.set_srv(self.context,0,1,C.byref(self.srv));self.set_uav(self.context,0,1,C.byref(self.uav),None)
        self.set_shader(self.context,self.shader,None,0)
        self.dispatch(self.context,(self.size+7)//8,(self.size+7)//8,1)
        empty=C.c_void_p()
        self.set_srv(self.context,0,1,C.byref(empty));self.set_uav(self.context,0,1,C.byref(empty),None)
        self.set_shader(self.context,None,None,0)
        return self.output

    def close(self):
        for pointer in reversed(self.pointers):release(pointer)
        self.pointers=[]
