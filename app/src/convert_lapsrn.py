"""Convert TF-LapSRN LapSRN_x8.pb (NHWC) to an equivalent NCHW ONNX model.

The conversion reads the TensorFlow GraphDef directly (no TensorFlow install),
maps every op to ONNX, and transposes HWIO convolution kernels to OIHW.
The resulting model takes [1, 1, H, W] float32 in [0, 1] and produces
[1, 1, 8H, 8W] float32 in [0, 1], matching OpenCV dnn_superres preprocessing.
"""
from __future__ import annotations

import argparse
import struct
from collections import deque
from pathlib import Path

import numpy as np
import onnx
from onnx import TensorProto, helper, numpy_helper

TF_DT_NP = {1: np.float32, 2: np.float64, 3: np.int32, 4: np.uint8,
            6: np.int8, 10: np.float16, 19: np.bool_}
ONNX_DT = {np.float32: TensorProto.FLOAT, np.int32: TensorProto.INT32,
           np.float16: TensorProto.FLOAT16, np.int64: TensorProto.INT64}


def read_varint(buf: bytes, pos: int) -> tuple[int, int]:
    result = 0
    shift = 0
    while True:
        byte = buf[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return result, pos
        shift += 7


def iter_fields(buf: bytes):
    pos = 0
    while pos < len(buf):
        tag, pos = read_varint(buf, pos)
        field, wire = tag >> 3, tag & 7
        if wire == 2:
            length, pos = read_varint(buf, pos)
            yield field, wire, buf[pos:pos + length]
            pos += length
        elif wire == 0:
            value, pos = read_varint(buf, pos)
            yield field, wire, value
        elif wire == 5:
            yield field, wire, buf[pos:pos + 4]
            pos += 4
        elif wire == 1:
            yield field, wire, buf[pos:pos + 8]
            pos += 8
        else:
            raise ValueError(f"Unsupported protobuf wire type {wire}")


def parse_shape(buf: bytes) -> list[int]:
    dims = []
    for f, w, v in iter_fields(buf):
        if f == 2 and w == 2:  # Dim
            for df, dw, dv in iter_fields(v):
                if df == 1 and dw == 0:
                    dims.append(dv)
    return dims


def parse_tensor(buf: bytes) -> np.ndarray | None:
    dtype = None
    shape = []
    raw = None
    packed_float = None
    single_float = None
    for f, w, v in iter_fields(buf):
        if f == 1 and w == 0:
            dtype = TF_DT_NP.get(v)
        elif f == 2 and w == 2:
            shape = parse_shape(v)
        elif f == 4 and w == 2:
            raw = v
        elif f == 5 and w == 5:
            single_float = struct.unpack("<f", v)[0]
        elif f == 5 and w == 2:
            packed_float = v
    if dtype is None:
        return None
    if raw is not None:
        arr = np.frombuffer(raw, dtype=dtype)
    elif packed_float is not None:
        arr = np.frombuffer(packed_float, dtype=dtype)
    elif single_float is not None:
        arr = np.array([single_float], dtype=dtype)
    else:
        return None
    if shape:
        arr = arr.reshape(shape)
    return arr.copy()


def parse_attr_value(buf: bytes):
    for f, w, v in iter_fields(buf):
        if f == 1 and w == 2:  # list
            ints = []
            for lf, lw, lv in iter_fields(v):
                if lf == 3 and lw == 0:
                    ints.append(lv)
                elif lf == 3 and lw == 2:
                    pos = 0
                    while pos < len(lv):
                        x, pos = read_varint(lv, pos)
                        ints.append(x)
            return ("list", ints)
        if f == 2 and w == 2:
            return ("s", v.decode("utf-8", "replace"))
        if f == 3 and w == 0:
            return ("i", v)
        if f == 5 and w == 0:
            return ("b", bool(v))
        if f == 7 and w == 2:
            return ("shape", parse_shape(v))
        if f == 8 and w == 2:
            return ("tensor", parse_tensor(v))
    return (None, None)


def parse_graphdef(path: Path) -> list[dict]:
    data = path.read_bytes()
    pos = 0
    nodes = []
    while pos < len(data):
        tag, pos = read_varint(data, pos)
        length, pos = read_varint(data, pos)
        body = data[pos:pos + length]
        pos += length
        if tag >> 3 != 1:  # GraphDef.node
            continue
        node = {"name": "", "op": "", "inputs": [], "attrs": {}}
        for f, w, v in iter_fields(body):
            if f == 1 and w == 2:
                node["name"] = v.decode("utf-8", "replace")
            elif f == 2 and w == 2:
                node["op"] = v.decode("utf-8", "replace")
            elif f == 3 and w == 2:
                node["inputs"].append(v.decode("utf-8", "replace"))
            elif f == 5 and w == 2:
                key = ""
                for af, aw, av in iter_fields(v):
                    if af == 1 and aw == 2:
                        key = av.decode("utf-8", "replace")
                    elif af == 2 and aw == 2:
                        node["attrs"][key] = parse_attr_value(av)
        nodes.append(node)
    return nodes


def tf_same_pads(kernel: int, stride: int = 1) -> list[int]:
    """TF SAME padding for stride=1 (top, left, bottom, right)."""
    pad_total = max(kernel - stride, 0)
    before = pad_total // 2
    after = pad_total - before
    return [before, before, after, after]


def topological_order(nodes: list[dict]) -> list[dict]:
    by_name = {n["name"]: n for n in nodes}
    indegree = {n["name"]: 0 for n in nodes}
    children: dict[str, list[str]] = {n["name"]: [] for n in nodes}
    for n in nodes:
        for raw_in in n["inputs"]:
            src = raw_in.lstrip("^")
            if src in by_name:
                indegree[n["name"]] += 1
                children[src].append(n["name"])
    queue = deque(n["name"] for n in nodes if indegree[n["name"]] == 0)
    ordered = []
    while queue:
        name = queue.popleft()
        ordered.append(by_name[name])
        for child in children[name]:
            indegree[child] -= 1
            if indegree[child] == 0:
                queue.append(child)
    if len(ordered) != len(nodes):
        raise ValueError("GraphDef contains a cycle or unresolved dependency")
    return ordered


def convert(pb_path: Path, onnx_path: Path) -> dict:
    nodes = topological_order(parse_graphdef(pb_path))
    constants: dict[str, np.ndarray] = {}
    initializers: list = []
    onnx_nodes: list = []
    produced: set[str] = set()

    def to_4d(name: str, arr: np.ndarray) -> str:
        """Register a constant as a rank-4 initializer matching NCHW tensors."""
        if arr.ndim == 0:
            arr = arr.reshape(1, 1, 1, 1)
        elif arr.ndim == 1:
            arr = arr.reshape(1, arr.shape[0], 1, 1)
        initializers.append(numpy_helper.from_array(arr.astype(np.float32), name=name))
        return name

    for node in nodes:
        op = node["op"]
        name = node["name"]
        ins = ["input" if x.lstrip("^") == "IteratorGetNext" else x.lstrip("^")
               for x in node["inputs"]]
        if op == "Const":
            arr = node["attrs"]["value"][1]
            if arr is None:
                continue
            constants[name] = arr
            if arr.dtype == np.int32 and arr.size == 4:
                continue  # perm constants are folded into layout conversion
            continue
        if op == "Placeholder":
            if name != "IteratorGetNext":
                raise ValueError(f"Unexpected placeholder: {name}")
            continue
        if op == "Transpose":
            # TF output is NHWC -> NCHW [0,3,1,2]; our graph is already NCHW.
            # Skip the final layout transpose; the consumer gets NCHW directly.
            continue
        if op == "Conv2D":
            if len(ins) != 2:
                raise ValueError(f"Unsupported Conv2D inputs: {name} {ins}")
            x, w_name = ins
            w = constants[w_name]
            if w.ndim != 4:
                raise ValueError(f"Bad kernel shape for {name}: {w.shape}")
            kh, kw, c_in, c_out = w.shape
            strides = node["attrs"].get("strides", ("list", [1, 1, 1, 1]))[1]
            padding = node["attrs"].get("padding", ("s", "SAME"))[1]
            fmt = node["attrs"].get("data_format", ("s", "NHWC"))[1]
            if fmt != "NHWC" or padding != "SAME" or strides[1:3] != [1, 1]:
                raise ValueError(f"Unsupported Conv2D config on {name}: {fmt}/{padding}/{strides}")
            w_oihw = np.ascontiguousarray(np.transpose(w, (3, 2, 0, 1)))
            w_out = f"{name}__W"
            initializers.append(numpy_helper.from_array(w_oihw.astype(np.float32), name=w_out))
            pads = tf_same_pads(kh) if kh == kw else [tf_same_pads(kh)[0], tf_same_pads(kw)[0],
                                                     tf_same_pads(kh)[2], tf_same_pads(kw)[2]]
            onnx_nodes.append(helper.make_node(
                "Conv", [x, w_out], [name], name=name,
                pads=pads, strides=[1, 1], dilations=[1, 1], group=1,
            ))
            produced.add(name)
            continue
        if op == "DepthToSpace":
            block = node["attrs"]["block_size"][1]
            fmt = node["attrs"].get("data_format", ("s", "NHWC"))[1]
            if fmt != "NHWC" or block != 2:
                raise ValueError(f"Unsupported DepthToSpace config on {name}: {fmt}/{block}")
            onnx_nodes.append(helper.make_node(
                "DepthToSpace", [ins[0]], [name], name=name, blocksize=block, mode="CRD",
            ))
            produced.add(name)
            continue
        if op in ("Add", "Sub", "Mul", "Relu"):
            if op == "Relu":
                onnx_nodes.append(helper.make_node("Relu", [ins[0]], [name], name=name))
                produced.add(name)
                continue
            inputs = []
            for inp in ins:
                if inp in constants:
                    inputs.append(to_4d(f"{name}__const_{len(inputs)}", constants[inp].astype(np.float32)))
                else:
                    inputs.append(inp)
            onnx_nodes.append(helper.make_node(op, inputs, [name], name=name))
            produced.add(name)
            continue
        raise ValueError(f"Unsupported TensorFlow op {op} on node {name}")

    # sub_35 is the 8x output before the NHWC->NCHW transpose.
    output_src = "sub_35"
    if output_src not in produced:
        raise ValueError(f"Expected 8x output node {output_src} not produced")
    onnx_nodes.append(helper.make_node("Identity", [output_src], ["output"], name="final_output"))

    graph = helper.make_graph(
        onnx_nodes, "LapSRN_x8",
        [helper.make_tensor_value_info("input", TensorProto.FLOAT, [1, 1, "H", "W"])],
        [helper.make_tensor_value_info("output", TensorProto.FLOAT, [1, 1, "H8", "W8"])],
        initializer=initializers,
    )
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 13)])
    model.ir_version = 8
    onnx.checker.check_model(model)
    onnx_path.parent.mkdir(parents=True, exist_ok=True)
    onnx.save(model, str(onnx_path))
    return {
        "pb": str(pb_path), "onnx": str(onnx_path),
        "onnx_nodes": len(onnx_nodes), "initializers": len(initializers),
        "bytes": onnx_path.stat().st_size,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("pb", type=Path)
    ap.add_argument("onnx_out", type=Path)
    args = ap.parse_args()
    info = convert(args.pb, args.onnx_out)
    for k, v in info.items():
        print(f"{k}: {v}")


if __name__ == "__main__":
    main()
