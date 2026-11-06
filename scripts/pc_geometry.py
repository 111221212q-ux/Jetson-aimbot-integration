"""Explicit square PC capture geometry shared by profile, capture and codec."""
MODES={(640,640):1,(416,416):2,(416,932):2,(640,1280):2}  # (wire side, native centre-ROI side): protocol version.

def geometry(size=640,crop_size=640):
    if type(size) is not int or type(crop_size) is not int or (size,crop_size) not in MODES:
        raise ValueError('仅支持原像素416→416或640→640，以及等比932→416或1280→640')
    return size,crop_size,MODES[size,crop_size]

def profile_geometry(profile):
    pc=profile.get('capture',{}).get('pc',{})
    return geometry(pc.get('input_size',640),pc.get('crop_size',640))
