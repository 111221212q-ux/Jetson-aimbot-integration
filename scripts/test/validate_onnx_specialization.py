"""Validate static-grid specialization against original inference and raw DFL."""
import argparse
import json
from pathlib import Path
import sys
import tempfile

import cv2
import numpy as np
import onnx
import onnxruntime as ort

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from specialize_yolov8_onnx import grid, specialize


def session(model):
    options=ort.SessionOptions()
    options.intra_op_num_threads=1
    options.inter_op_num_threads=1
    return ort.InferenceSession(model.SerializeToString(),options,providers=['CPUExecutionProvider'])


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source',type=Path)
    parser.add_argument('image',type=Path)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    original=onnx.load(args.source)
    identity,_=specialize(args.source,640)
    large,_=specialize(args.source,1024)
    source_session,identity_session=session(original),session(identity)
    image=cv2.imread(str(args.image))
    assert image is not None and image.shape[:2]==(1080,1920)
    crop640=image[220:860,640:1280]
    input640=np.ascontiguousarray(crop640[:,:,::-1].transpose(2,0,1)[None],dtype=np.float32)/255
    baseline=source_session.run(None,{'images':input640})[0]
    same=identity_session.run(None,{'images':input640})[0]
    np.testing.assert_array_equal(baseline,same)
    # Validate the exporter grids independently using the upstream torch helper.
    import torch
    import ultralytics
    from ultralytics.utils.tal import make_anchors
    points,strides=grid(1024)
    anchors_ref,strides_ref=make_anchors([torch.empty(1,1,1024//s,1024//s) for s in (8,16,32)],torch.tensor([8,16,32]),.5)
    np.testing.assert_array_equal(points[0].T,anchors_ref.numpy())
    np.testing.assert_array_equal(strides.T,strides_ref.numpy())
    # Expose pre-decoding head output; decode DFL independently in numpy.
    raw_name='/model.22/Concat_3_output_0'
    large.graph.output.append(onnx.helper.make_tensor_value_info(raw_name,onnx.TensorProto.FLOAT,[1,66,21504]))
    onnx.checker.check_model(large,full_check=True)
    large_session=session(large)
    crop=image[28:1052,448:1472]
    tensor=np.ascontiguousarray(crop[:,:,::-1].transpose(2,0,1)[None],dtype=np.float32)/255
    actual,raw=large_session.run(None,{'images':tensor})
    distribution=raw[:,:64].reshape(1,4,16,21504)
    exponential=np.exp(distribution-distribution.max(axis=2,keepdims=True))
    distance=(exponential/exponential.sum(axis=2,keepdims=True)*np.arange(16,dtype=np.float32)[None,None,:,None]).sum(axis=2)
    left_top=points-distance[:,:2]
    right_bottom=points+distance[:,2:]
    decoded=np.concatenate(((left_top+right_bottom)/2,right_bottom-left_top),axis=1)*strides
    expected=np.concatenate((decoded,1/(1+np.exp(-np.clip(raw[:,64:],-80,80)))),axis=1)
    np.testing.assert_allclose(actual,expected,atol=.002,rtol=2e-5)
    assert actual.shape==(1,6,21504) and np.isfinite(actual).all()
    # Reject unsupported grids and malformed dimensions rather than silently export.
    rejected=0
    with tempfile.TemporaryDirectory() as directory:
        modified=onnx.load(args.source)
        for constant in modified.graph.initializer:
            if constant.name=='/model.22/Constant_9_output_0':
                value=onnx.numpy_helper.to_array(constant).copy();value.flat[0]+=1
                constant.CopyFrom(onnx.numpy_helper.from_array(value,constant.name))
        path=Path(directory)/'wrong-grid.onnx';onnx.save(modified,path)
        for model,size in ((path,1024),(args.source,1000),(args.source,0)):
            try:specialize(model,size)
            except ValueError:rejected+=1
    assert rejected==3
    result={'identity_640_bit_exact':True,'output_shape':list(actual.shape),
            'independent_decode_max_abs_error':float(np.abs(actual-expected).max()),
            'grid_matches_ultralytics':ultralytics.__version__,'invalid_cases_rejected':rejected,
            'image':str(args.image),'onnxruntime':ort.__version__}
    args.output.write_text(json.dumps(result,indent=2))
    print(json.dumps(result,indent=2))


if __name__=='__main__':main()
