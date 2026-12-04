#!/usr/bin/env python3
"""Build the INT8 BGE-small file from the pinned FP16 file: python build_int8_bge.py FP16_ONNX OUT_ONNX

A build-machine tool (the Pi needs no onnx package). Needs onnx 1.23.2 and onnxruntime 1.32.0. The FP16 weights are
widened to FP32, then the MatMul weights alone are quantised per channel to signed 8 bit; attention stays float.
The result must match setup.INT8_ONNX_SHA256, the artifact qualified on the Pi (docs/STATUS.md, 2026-12-04)."""

import hashlib
import importlib.util
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

VERSIONS = {"onnx": "1.23.2", "onnxruntime": "1.32.0"}


def pins():
    spec = importlib.util.spec_from_file_location("me4_pi_setup", Path(__file__).with_name("setup.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.ASSETS["bge-small/model_optimized.onnx"], module.INT8_ONNX_SHA256


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def widen(source, target):
    import onnx
    import numpy as np
    from onnx import TensorProto, numpy_helper

    def fp32(tensor):
        return numpy_helper.from_array(numpy_helper.to_array(tensor).astype(np.float32), tensor.name)

    model = onnx.load(source)
    for tensor in model.graph.initializer:
        if tensor.data_type == TensorProto.FLOAT16:
            tensor.CopyFrom(fp32(tensor))
    for node in model.graph.node:
        for attribute in node.attribute:
            if node.op_type == "Cast" and attribute.name == "to" and attribute.i == TensorProto.FLOAT16:
                attribute.i = TensorProto.FLOAT
            if attribute.type == onnx.AttributeProto.TENSOR and attribute.t.data_type == TensorProto.FLOAT16:
                attribute.t.CopyFrom(fp32(attribute.t))
    for value in [*model.graph.value_info, *model.graph.output, *model.graph.input]:
        if value.type.tensor_type.elem_type == TensorProto.FLOAT16:
            value.type.tensor_type.elem_type = TensorProto.FLOAT
    onnx.save(model, target)


def build(source, out):
    import onnx
    import onnxruntime
    from onnxruntime.quantization import QuantType, quantize_dynamic

    source_pin, out_pin = pins()
    have = {"onnx": onnx.__version__, "onnxruntime": onnxruntime.__version__}
    if have != VERSIONS:
        raise SystemExit(f"Needs {VERSIONS}; found {have}.")
    if digest(source) != source_pin:
        raise SystemExit("The source is not the pinned FP16 BGE file.")
    out = Path(out)
    with TemporaryDirectory() as scratch:
        wide, narrow = Path(scratch) / "bge_fp32.onnx", Path(scratch) / "model_optimized.onnx"
        widen(source, wide)
        quantize_dynamic(wide, narrow, weight_type=QuantType.QInt8, per_channel=True, op_types_to_quantize=["MatMul"])
        if (got := digest(narrow)) != out_pin:
            raise SystemExit(f"Built {got}, not the pinned {out_pin}. Nothing was written.")
        out.write_bytes(narrow.read_bytes())
    print(f"{out} {out_pin}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    build(sys.argv[1], sys.argv[2])
