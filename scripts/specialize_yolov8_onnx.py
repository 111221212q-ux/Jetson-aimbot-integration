"""Specialize a validated, simplified Ultralytics YOLOv8 Detect ONNX square grid.

Only the Detect grid/DFL shapes change; trained tensors remain byte-identical.
Unsupported graphs fail before an output is written. Original ONNX is preserved.
Reference: Ultralytics v8.3.235 Detect._inference and utils.tal.make_anchors.
"""
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import onnx
from onnx import numpy_helper


def grid(size):
    points, strides = [], []
    for stride in (8, 16, 32):
        side = size//stride
        y, x = np.meshgrid(np.arange(side)+.5, np.arange(side)+.5, indexing='ij')
        points.append(np.stack((x.ravel(), y.ravel()))[None])
        strides.append(np.full((1, side*side), stride))
    return np.concatenate(points, axis=2), np.concatenate(strides, axis=1)


def specialize(source, size):
    if type(size) is not int or size < 32 or size > 1056 or size % 32:
        raise ValueError('Size must be a positive multiple of32, <=1056')
    model = onnx.load(source)
    onnx.checker.check_model(model)
    if len(model.graph.input)!=1 or len(model.graph.output)!=1:
        raise ValueError('One input and one raw Detect output required')
    dims = [dim.dim_value for dim in model.graph.input[0].type.tensor_type.shape.dim]
    if len(dims)!=4 or dims[:2]!=[1,3] or dims[2]!=dims[3] or dims[2]%32:
        raise ValueError('Expected static square batch1 RGB input')
    old_size = dims[2]
    old_points, old_strides = grid(old_size)
    points, strides = grid(size)
    old_count, count = old_points.shape[-1], points.shape[-1]
    output_dims = [d.dim_value for d in model.graph.output[0].type.tensor_type.shape.dim]
    if len(output_dims)!=3 or output_dims[0]!=1 or output_dims[2]!=old_count or output_dims[1]<5:
        raise ValueError('Unsupported raw Detect output')
    constants = {tensor.name:tensor for tensor in model.graph.initializer}
    arrays = {name:numpy_helper.to_array(tensor) for name,tensor in constants.items()}
    replacements = {}
    for suffix, expected, replacement in (
        ('/model.22/Constant_9_output_0', old_points, points),
        ('/model.22/Constant_10_output_0', old_points, points),
        ('/model.22/Constant_12_output_0', old_strides, strides),
        ('/model.22/dfl/Constant_output_0', np.array([1,4,16,old_count]), np.array([1,4,16,count])),
        ('/model.22/dfl/Constant_1_output_0', np.array([1,4,old_count]), np.array([1,4,count])),
    ):
        if suffix not in arrays or not np.array_equal(arrays[suffix], expected.astype(arrays[suffix].dtype)):
            raise ValueError(f'Unsupported grid or DFL tensor: {suffix}')
        replacements[suffix] = replacement.astype(arrays[suffix].dtype)
    nodes = {node.name:node for node in model.graph.node}
    for operation, inputs in (
        ('/model.22/Sub', ['/model.22/Constant_9_output_0','/model.22/Slice_output_0']),
        ('/model.22/Add_1', ['/model.22/Constant_10_output_0','/model.22/Slice_1_output_0']),
        ('/model.22/Mul_2', ['/model.22/Concat_4_output_0','/model.22/Constant_12_output_0']),
    ):
        if operation not in nodes or list(nodes[operation].input)!=inputs:
            raise ValueError(f'Unsupported decoding topology: {operation}')
    if any(node.op_type=='Constant' for node in model.graph.node):
        raise ValueError('Expected simplified initializer constants')
    for node in model.graph.node:
        if node.op_type=='Resize':
            if len(node.input)!=3 or not np.array_equal(arrays.get(node.input[2]), np.array([1,1,2,2])):
                raise ValueError('Unsupported resizing topology')
    unchanged = {name:hashlib.sha256(tensor.SerializeToString()).hexdigest()
                 for name,tensor in constants.items() if name not in replacements}
    for name,array in replacements.items():
        constants[name].CopyFrom(numpy_helper.from_array(array, name))
    for axis in (2,3):
        model.graph.input[0].type.tensor_type.shape.dim[axis].dim_value=size
    model.graph.output[0].type.tensor_type.shape.dim[2].dim_value=count
    del model.graph.value_info[:]  # Re-infer stale intermediate640 shapes.
    for prop in model.metadata_props:
        if prop.key=='imgsz':
            prop.value=str([size,size])
    model = onnx.shape_inference.infer_shapes(model, strict_mode=True)
    onnx.checker.check_model(model, full_check=True)
    inferred = [d.dim_value for d in model.graph.output[0].type.tensor_type.shape.dim]
    if inferred != [1,output_dims[1],count]:
        raise ValueError(f'Unexpected inferred output {inferred}')
    actual = {tensor.name:hashlib.sha256(tensor.SerializeToString()).hexdigest()
              for tensor in model.graph.initializer if tensor.name not in replacements}
    if unchanged != actual:
        raise ValueError('A trained or unrelated constant tensor changed')
    return model, {'source_size':old_size,'size':size,'anchors':count,
                   'changed_constants':list(replacements),'unchanged_tensors':len(unchanged)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('destination', type=Path)
    parser.add_argument('--size', type=int, required=True)
    args = parser.parse_args()
    if args.source.resolve()==args.destination.resolve():
        parser.error('Preserve the source; choose a separate destination')
    model, report = specialize(args.source, args.size)
    args.destination.parent.mkdir(parents=True, exist_ok=True)
    onnx.save(model, args.destination)
    report['source_sha256']=hashlib.sha256(args.source.read_bytes()).hexdigest()
    report['output_sha256']=hashlib.sha256(args.destination.read_bytes()).hexdigest()
    print(json.dumps(report, indent=2))


if __name__=='__main__':
    main()
