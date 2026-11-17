"""Public DXGI duplication with GPU centre crop/area resize before CPU readback.

Source timestamps are DXGI LastPresentTime/QPC, not CPU compression completion.
The sender separately checks that its selected game occupies the foreground.
"""
import ctypes as C
from ctypes import wintypes as W
import uuid
import cv2
import numpy as np
from pc_geometry import geometry

STAGING_BUFFER_COUNT = 3
# Poll sub-millisecond copies without a scheduler-quantized Sleep or a GPU wait.
READBACK_POLL_US = 500
CREATE_WAITABLE_TIMER_HIGH_RESOLUTION = 0x2
TIMER_MODIFY_STATE_AND_SYNCHRONIZE = 0x100002
D3D11_MAP_READ = 1
D3D11_MAP_FLAG_DO_NOT_WAIT = 0x100000
DXGI_ERROR_WAS_STILL_DRAWING = 0x887A000A
DXGI_ERROR_WAIT_TIMEOUT = 0x887A0027

class GUID(C.Structure):
    _fields_=[('data',C.c_ubyte*16)]
    def __init__(self,value):super().__init__((C.c_ubyte*16).from_buffer_copy(uuid.UUID(value).bytes_le))
class OutputDesc(C.Structure):
    _fields_=[('name',W.WCHAR*32),('rect',W.RECT),('attached',W.BOOL),('rotation',W.UINT),('monitor',W.HANDLE)]
class Rational(C.Structure):_fields_=[('numerator',W.UINT),('denominator',W.UINT)]
class ModeDesc(C.Structure):
    _fields_=[('width',W.UINT),('height',W.UINT),('refresh',Rational),('format',W.UINT),('scanline',W.UINT),('scaling',W.UINT)]
class DupDesc(C.Structure):_fields_=[('mode',ModeDesc),('rotation',W.UINT),('system_memory',W.BOOL)]
class PointerPosition(C.Structure):_fields_=[('point',W.POINT),('visible',W.BOOL)]
class FrameInfo(C.Structure):
    _fields_=[('present',C.c_int64),('mouse',C.c_int64),('accumulated',W.UINT),('coalesced',W.BOOL),
              ('protected',W.BOOL),('pointer',PointerPosition),('metadata',W.UINT),('shape',W.UINT)]
class SampleDesc(C.Structure):_fields_=[('count',W.UINT),('quality',W.UINT)]
class TextureDesc(C.Structure):
    _fields_=[('width',W.UINT),('height',W.UINT),('mip_levels',W.UINT),('array_size',W.UINT),
              ('format',W.UINT),('sample',SampleDesc),('usage',W.UINT),('bind',W.UINT),('cpu',W.UINT),('misc',W.UINT)]
class Box(C.Structure):
    _fields_=[('left',W.UINT),('top',W.UINT),('front',W.UINT),('right',W.UINT),('bottom',W.UINT),('back',W.UINT)]
class Mapped(C.Structure):_fields_=[('data',C.c_void_p),('row_pitch',W.UINT),('depth_pitch',W.UINT)]

def method(pointer,index,restype,*argtypes):
    table=C.cast(pointer,C.POINTER(C.POINTER(C.c_void_p))).contents
    return C.WINFUNCTYPE(restype,C.c_void_p,*argtypes)(table[index])
def release(pointer):
    if pointer:method(pointer,2,W.ULONG)(pointer)
def check(result):
    if result<0:raise OSError(f'DXGI HRESULT0x{result&0xffffffff:08x}')

kernel=C.WinDLL('kernel32')
kernel.CreateWaitableTimerExW.argtypes=(C.c_void_p,W.LPCWSTR,W.DWORD,W.DWORD)
kernel.CreateWaitableTimerExW.restype=W.HANDLE
kernel.SetWaitableTimer.argtypes=(W.HANDLE,C.POINTER(C.c_int64),W.LONG,C.c_void_p,C.c_void_p,W.BOOL)
kernel.SetWaitableTimer.restype=W.BOOL
kernel.WaitForSingleObject.argtypes=(W.HANDLE,W.DWORD)
kernel.WaitForSingleObject.restype=W.DWORD
kernel.CloseHandle.argtypes=(W.HANDLE,)
kernel.CloseHandle.restype=W.BOOL
frequency=C.c_int64();kernel.QueryPerformanceFrequency(C.byref(frequency))
def clock_us():
    counter=C.c_int64();kernel.QueryPerformanceCounter(C.byref(counter))
    return counter.value*1000000//frequency.value

class Capture:
    def __init__(self,monitor=0,desktop=(2560,1440),size=640,crop_size=640):
        geometry(size,crop_size)
        if min(desktop)<crop_size:raise ValueError('Desktop is smaller than centre crop')
        self.pointers=[];self.size=size;self.crop_size=crop_size;self.resize=None
        self._free_staging=[]
        self._pending=[]
        self._last_read_us=0
        self._poll_timer=None
        try:
            factory=C.c_void_p();dxgi=C.WinDLL('dxgi')
            dxgi.CreateDXGIFactory1.argtypes=[C.POINTER(GUID),C.POINTER(C.c_void_p)]
            check(dxgi.CreateDXGIFactory1(C.byref(GUID('770aae78-f26f-4dba-a829-253c83d1b387')),C.byref(factory)))
            self.pointers.append(factory)
            adapter=C.c_void_p()
            check(method(factory,12,C.c_long,W.UINT,C.POINTER(C.c_void_p))(factory,0,C.byref(adapter)))
            self.pointers.append(adapter)
            output=C.c_void_p()
            check(method(adapter,7,C.c_long,W.UINT,C.POINTER(C.c_void_p))(adapter,monitor,C.byref(output)))
            self.pointers.append(output)
            output_desc=OutputDesc()
            check(method(output,7,C.c_long,C.POINTER(OutputDesc))(output,C.byref(output_desc)))
            self.desktop_rect=output_desc.rect
            output1=C.c_void_p()
            check(method(output,0,C.c_long,C.POINTER(GUID),C.POINTER(C.c_void_p))(
                output,C.byref(GUID('00cddea8-939b-4b83-a340-a685226666cc')),C.byref(output1)))
            self.pointers.append(output1)
            self.device=C.c_void_p();self.context=C.c_void_p();d3d=C.WinDLL('d3d11')
            d3d.D3D11CreateDevice.argtypes=[C.c_void_p,W.UINT,C.c_void_p,W.UINT,C.c_void_p,W.UINT,
                W.UINT,C.POINTER(C.c_void_p),C.c_void_p,C.POINTER(C.c_void_p)]
            check(d3d.D3D11CreateDevice(adapter,0,None,0x20,None,0,7,C.byref(self.device),None,C.byref(self.context)))
            self.pointers.extend([self.device,self.context])
            self.duplicate=C.c_void_p()
            check(method(output1,22,C.c_long,C.c_void_p,C.POINTER(C.c_void_p))(output1,self.device,C.byref(self.duplicate)))
            self.pointers.append(self.duplicate)
            desc=DupDesc();method(self.duplicate,7,None,C.POINTER(DupDesc))(self.duplicate,C.byref(desc))
            if (desc.mode.width,desc.mode.height)!=tuple(desktop) or desc.mode.format!=87 or desc.rotation!=1:
                raise ValueError('Capture requires unrotated native expected desktop in8-bit BGRA')
            self.width,self.height=desktop
            self.refresh=desc.mode.refresh.numerator/max(1,desc.mode.refresh.denominator)
            left=(self.width-crop_size)//2;top=(self.height-crop_size)//2
            self.box=Box(left,top,0,left+crop_size,top+crop_size,1)
            if crop_size!=size:
                from pc_resize import AreaResize
                self.resize=AreaResize(self.device,self.context,crop_size,size)
            texture_desc=TextureDesc(size,size,1,1,28 if self.resize else 87,SampleDesc(1,0),3,0,0x20000,0)
            create_texture=method(self.device,5,C.c_long,C.POINTER(TextureDesc),C.c_void_p,C.POINTER(C.c_void_p))
            for _ in range(STAGING_BUFFER_COUNT):
                staging=C.c_void_p()
                check(create_texture(self.device,C.byref(texture_desc),None,C.byref(staging)))
                self.pointers.append(staging)
                self._free_staging.append(staging)
            self.staging=self._free_staging[0]
            self.acquire=method(self.duplicate,8,C.c_long,W.UINT,C.POINTER(FrameInfo),C.POINTER(C.c_void_p))
            self.release_frame=method(self.duplicate,14,C.c_long)
            self.copy=method(self.context,46,None,C.c_void_p,W.UINT,W.UINT,W.UINT,W.UINT,
                             C.c_void_p,W.UINT,C.POINTER(Box))
            self.map=method(self.context,14,C.c_long,C.c_void_p,W.UINT,W.UINT,W.UINT,C.POINTER(Mapped))
            self.unmap=method(self.context,15,None,C.c_void_p,W.UINT)
            self._poll_timer=kernel.CreateWaitableTimerExW(None,None,CREATE_WAITABLE_TIMER_HIGH_RESOLUTION,
                                                          TIMER_MODIFY_STATE_AND_SYNCHRONIZE)
        except BaseException:
            self.close();raise

    def next(self,timeout_ms=20):
        ready=self._read_latest()
        if ready is not None:
            return ready
        acquire_timeout=timeout_ms
        if self._pending:
            acquire_timeout=0 if self._poll_timer else min(timeout_ms,1)
        self._queue_next(acquire_timeout)
        ready=self._read_latest()
        if ready is not None or not self._pending or not self._poll_timer or not timeout_ms:
            return ready
        delay=C.c_int64(-READBACK_POLL_US*10)  # Relative due time in 100 ns units.
        if kernel.SetWaitableTimer(self._poll_timer,C.byref(delay),0,None,None,False):
            kernel.WaitForSingleObject(self._poll_timer,1)
        return self._read_latest()

    def _queue_next(self,timeout_ms):
        info=FrameInfo();resource=C.c_void_p();texture=C.c_void_p()
        result=self.acquire(self.duplicate,timeout_ms,C.byref(info),C.byref(resource))
        if result&0xffffffff==DXGI_ERROR_WAIT_TIMEOUT:return
        check(result)
        try:
            if not info.present or not info.accumulated or info.protected or not self._free_staging:
                return
            check(method(resource,0,C.c_long,C.POINTER(GUID),C.POINTER(C.c_void_p))(
                resource,C.byref(GUID('6f15aaf2-d208-4e89-9ab4-489535d34f9c')),C.byref(texture)))
            staging=self._free_staging.pop()
            if self.resize:
                self.copy(self.context,self.resize.input,0,0,0,0,texture,0,C.byref(self.box))
                resized=self.resize.run()
                self.copy(self.context,staging,0,0,0,0,resized,0,None)
            else:self.copy(self.context,staging,0,0,0,0,texture,0,C.byref(self.box))
            captured=info.present*1000000//frequency.value
            self._pending.append((staging,captured))
        finally:
            release(texture);release(resource);check(self.release_frame(self.duplicate))

    def _read_latest(self):
        result=None
        pending=[]
        for staging,captured in reversed(self._pending):
            mapped=Mapped()
            hr=self.map(self.context,staging,0,D3D11_MAP_READ,D3D11_MAP_FLAG_DO_NOT_WAIT,C.byref(mapped))
            if hr&0xffffffff==DXGI_ERROR_WAS_STILL_DRAWING:
                pending.append((staging,captured))
                continue
            check(hr)
            try:
                if result is None and captured>self._last_read_us:
                    memory=(C.c_ubyte*(mapped.row_pitch*self.size)).from_address(mapped.data)
                    bgra=np.ndarray((self.size,self.size,4),np.uint8,buffer=memory,strides=(mapped.row_pitch,4,1))
                    raw=cv2.cvtColor(bgra,cv2.COLOR_RGBA2BGR if self.resize else cv2.COLOR_BGRA2BGR).tobytes()
                    self._last_read_us=captured
                    result=(raw,captured,clock_us())
            finally:
                self.unmap(self.context,staging,0)
                self._free_staging.append(staging)
        self._pending=pending[::-1]
        return result

    def close(self):
        if self._poll_timer:
            kernel.CloseHandle(self._poll_timer)
            self._poll_timer=None
        if self.resize:self.resize.close();self.resize=None
        for pointer in reversed(self.pointers):release(pointer)
        self.pointers=[]
