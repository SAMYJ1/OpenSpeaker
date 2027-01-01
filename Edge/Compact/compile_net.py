"""Specialize the pinned streaming model for one live microphone on the Mac.

Emit fixed tensor offsets and a closed set of kernels. The speaker cannot load
an ONNX graph, choose new operators or evaluate commands from a profile.
"""

import argparse
import hashlib
import tempfile
from collections import defaultdict
from math import prod
from pathlib import Path

import numpy as np
import onnx
import onnxruntime as ort
from onnx import helper, numpy_helper

EXPECTED = {
    "encoder.onnx": "2ca84d6bfe73e1ea3c9c49f600f7cad1c9ddd423c53c906b8bfe802444dd78d5",
    "decoder.onnx": "63a22dd60f40fff082ac3e09afa507f6787da36df76ded2fbe145fa233e22c21",
    "joiner.onnx": "190d4067b4cc20b72a42a1916e69d92052000fb7051a427ebb1bc72a69207dc1",
    "tokens.txt": "2d3f32311f9b692b964da3c90e830258d3e78e013cb0c992dbfb15cd5a1a71b0",
}
ROM = 1 << 31


def checked(folder, name):
    file = folder / name
    if hashlib.sha256(file.read_bytes()).hexdigest() != EXPECTED[name]:
        raise ValueError("Unrecognized model file: " + name)
    return file


def session(path, target=None):
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = opts.inter_op_num_threads = 1
    opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_DISABLE_ALL
    if target:
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_BASIC
        opts.optimized_model_filepath = str(target)
    return ort.InferenceSession(path, sess_options=opts, providers=["CPUExecutionProvider"])


def freeze(path):
    m = onnx.load(path)
    for inp in [*m.graph.input, *m.graph.output]:
        for dim in inp.type.tensor_type.shape.dim:
            if dim.dim_param == "N":
                dim.dim_value = 1
    with tempfile.TemporaryDirectory() as d:
        target = Path(d) / "static.onnx"
        session(m.SerializeToString(), target)
        net = onnx.shape_inference.infer_shapes(onnx.load(target), data_prop=True)
    g = net.graph
    # Execute a single frame on the build host to verify every intermediate
    # shape. This specific graph has no data-dependent sizes.
    results = [v.name for v in g.output]
    desc = {v.name: v for v in g.value_info}
    for node in g.node:
        for out in node.output:
            if out not in results:
                g.output.append(desc[out])
    probe = session(net.SerializeToString())
    feed = {
        i.name: np.zeros(i.shape, np.int64 if i.type == "tensor(int64)" else np.float32)
        for i in probe.get_inputs()
    }
    sizes = {k: v.shape for k, v in feed.items()}
    for v, y in zip(probe.get_outputs(), probe.run(None, feed), strict=True):
        sizes[v.name] = y.shape
    return g, feed, results, sizes


def require(cond, why="unexpected model geometry"):
    if not cond:
        raise ValueError(why)


class Storage:
    """Constants are shared by identical content, intermediates by lifetimes."""

    def __init__(self):
        self.data = bytearray()
        self.cache = {}
        self.top = 0
        self.high = 0
        self.live = {}

    def constant(self, arr, typ="<f4"):
        x = np.asarray(arr, dtype=typ, order="C").tobytes()
        if x not in self.cache:
            self.data += bytes(-len(self.data) % 16)
            self.cache[x] = ROM + len(self.data)
            self.data += x
        return self.cache[x]

    def alloc(self, name, count):
        size = (count * 4 + 15) & ~15
        start = 0
        for pos, length in sorted(self.live.values()):
            if start + size <= pos:
                break
            start = pos + length
        self.live[name] = (start, size)
        self.top = max(self.top, start + size)
        self.high = max(self.high, start + size)
        return start


def axis_product(shape, axis):
    axis %= len(shape)
    return prod(shape[:axis]), shape[axis], prod(shape[axis + 1 :])


def broadcast(shape, target):
    """A contiguous tensor repeated along outer and/or inner dimensions."""
    if shape == target or prod(shape) == 1:
        return 1
    p = np.arange(prod(shape)).reshape(shape)
    indices = np.broadcast_to(p, target).ravel()
    repeat = int(np.flatnonzero(indices)[0])
    require(
        np.array_equal(indices, np.arange(len(indices)) // repeat % p.size),
        f"broadcast {shape} to {target}",
    )
    return repeat


def indexes(op, shape, attrs, rest):
    x = np.arange(prod(shape), dtype=np.int32).reshape(shape)
    if op == "Transpose":
        return x.transpose(attrs["perm"])
    if op == "Expand":
        return np.broadcast_to(x, rest[0].tolist())
    if op == "GatherElements":
        return np.take_along_axis(x, rest[0], axis=attrs["axis"])
    if op == "Slice":
        starts, ends = rest[:2]
        axes = rest[2] if len(rest) > 2 else np.arange(len(starts))
        steps = rest[3] if len(rest) > 3 else np.ones_like(starts)
        select = [slice(None)] * x.ndim
        for start, end, axis, step in zip(starts, ends, axes, steps, strict=True):
            select[int(axis)] = slice(int(start), int(end), int(step))
        return x[tuple(select)]
    raise ValueError(op)


def combine_activations(nodes, fixed):
    # Both numerically stable and ordinary softplus forms occur in this graph.
    # Match data edges and constants before replacing their closed subgraph.
    patterns = [
        (
            "Sub Sub Abs Neg Exp Add Log Max Add Mul Sub Sub",
            [
                ("x", "shift"),
                ("zero", 0),
                (1,),
                (2,),
                (3,),
                ("one", 4),
                (5,),
                ("zero", 0),
                (7, 6),
                ("x", "slope"),
                (8, 9),
                (10, "bias"),
            ],
        ),
        (
            "Sub Exp Add Log Equal Where Mul Sub Sub",
            [
                ("x", "shift"),
                (0,),
                (1, "one"),
                (2,),
                (3, "infinity"),
                (4, 0, 3),
                ("x", "slope"),
                (5, 6),
                (7, "bias"),
            ],
        ),
    ]
    consumers = defaultdict(int)
    for node in nodes:
        for inp in node.input:
            consumers[inp] += 1
    i = 0
    while i < len(nodes):
        for pattern, edges in patterns:
            group = nodes[i : i + len(edges)]
            if " ".join(n.op_type for n in group) != pattern:
                continue
            var = {}
            expected = defaultdict(int)
            for n, inputs in zip(group, edges, strict=True):
                for key, actual in zip(inputs, n.input, strict=True):
                    if isinstance(key, int):
                        require(actual == group[key].output[0], "activation changed")
                        expected[actual] += 1
                    else:
                        require(var.setdefault(key, actual) == actual, "activation input mismatch")
            require(all(expected[k] == consumers[k] for k in expected))
            require(all(fixed[var[k]].size == 1 for k in ("one", "shift", "slope", "bias")))
            require(fixed[var["one"]].item() == 1)
            if "zero" in var:
                require(fixed[var["zero"]].item() == 0)
            if "infinity" in var:
                require(fixed[var["infinity"]].item() == np.inf)
            yield helper.make_node(
                "Swoosh", [var[k] for k in ("x", "shift", "slope", "bias")], list(group[-1].output)
            )
            i += len(group)
            break
        else:
            yield nodes[i]
            i += 1


def convolution_weights(w):
    # Signed 11-bit values leave headroom in a 32-bit sum, even for
    # the longest projection (384 multiplies). Scale each output separately.
    flat = w.reshape(len(w), -1)
    require(flat.shape[1] * 2047 * 2047 < 2**31)
    scale = np.maximum(np.max(np.abs(flat), axis=1), 1.0e-20) / 2047.0
    values = np.rint(flat / scale[:, None])
    require((abs(values) <= 2047).all())
    return np.frombuffer(
        scale.astype("<f4").tobytes() + values.astype("<i2").tobytes(), dtype=np.uint8
    )


class Transform:
    def __init__(self, static, store):
        g, feed, results, self.shape = static
        self.store = store
        self.fixed = {v.name: numpy_helper.to_array(v) for v in g.initializer}
        self.shape.update({k: v.shape for k, v in self.fixed.items()})
        self.addr = {}
        self.steps = []
        self.aux = 0
        self.store.live = {}
        self.store.high = 0
        for x in feed:
            self.reserve(x)
        # Keep input state disjoint from all outputs until the chunk finishes.
        nodes = list(combine_activations(g.node, self.fixed))
        last = {}
        for i, node in enumerate(nodes):
            for name in node.input:
                last[name] = i
        release = defaultdict(list)
        for name, i in last.items():
            if name not in results and name not in feed:
                release[i].append(name)
        for i, node in enumerate(nodes):
            for out in node.output:
                self.reserve(out)
            self.node(node)
            for name in release[i]:
                self.store.live.pop(name, None)
        self.peak = self.store.high
        self.io = ([self.addr[k] for k in feed], [self.addr[k] for k in results])
        self.trace = [(k, self.addr[k], prod(self.shape[k])) for k in results]

    def reserve(self, name):
        self.addr[name] = self.store.alloc(name, prod(self.shape[name]))

    def ref(self, k):
        if k in self.addr:
            return self.addr[k]
        return self.store.constant(self.fixed[k])

    def put(self, op, *args):
        args = [int(n) for n in args]
        require(len(args) <= 15 and all(0 <= n <= 0xFFFFFFFF for n in args), str((op, args)))
        self.steps.append(
            f"  {{ OP_{op.upper()}, {{" + ",".join(str(x) + "u" for x in args) + "} },"
        )

    def node(self, node):
        tag = node.op_type
        x = list(node.input)
        attrs = {v.name: helper.get_attribute_value(v) for v in node.attribute}
        outputs = node.output
        y = outputs[0]
        dst = self.addr[y]
        ys = self.shape[y]
        n = prod(ys)
        xs = [self.shape[k] for k in x]
        a = self.ref(x[0])
        if tag in ("Slice", "Transpose", "Expand", "GatherElements"):
            idx = indexes(tag, xs[0], attrs, [self.fixed[k] for k in x[1:]])
            require(idx.shape == ys)
            idx = idx.reshape(-1)
            if n <= 1 or np.all(np.diff(idx) == 1):
                self.put("copy", dst, a + 4 * int(idx[0]), n)
            else:
                # Store one offset per contiguous run rather than a large map.
                cuts = np.flatnonzero(np.diff(idx) != 1) + 1
                run = int(np.gcd.reduce(np.append(cuts, n)))
                offsets = idx[::run]
                require(np.array_equal((offsets[:, None] + np.arange(run)).ravel(), idx))
                self.put("gather", dst, a, self.store.constant(offsets, "<u4"), len(offsets), run)
        elif tag in ("Cast", "Unsqueeze", "Reshape"):
            require(n == prod(xs[0]))
            self.put("copy", dst, a, n)
        elif tag == "Concat":
            if len(x) == 1:
                self.put("copy", dst, a, n)
                return
            outer, k, inner = axis_product(xs[0], attrs["axis"])
            other, j, width = axis_product(xs[1], attrs["axis"])
            require(
                len(x) == 2 and outer == other and width == inner and outer * (k + j) * width == n
            )
            self.put(tag, dst, a, self.ref(x[1]), outer, k * inner, j * inner)
        elif tag in ("Add", "Sub", "Mul", "Max", "Equal", "LessOrEqual"):
            require(np.broadcast_shapes(*xs) == ys)
            self.put(
                tag,
                dst,
                a,
                self.ref(x[1]),
                n,
                prod(xs[0]),
                broadcast(xs[0], ys),
                prod(xs[1]),
                broadcast(xs[1], ys),
            )
        elif tag == "Where":
            require(np.broadcast_shapes(*xs) == ys and all(broadcast(s, ys) == 1 for s in xs))
            self.put(tag, dst, a, self.ref(x[1]), self.ref(x[2]), n, *map(prod, xs))
        elif tag in ("Log", "Exp", "Tanh", "Abs", "Neg", "Sigmoid"):
            require(xs[0] == ys)
            self.put(tag, dst, a, n)
        elif tag == "Swoosh":
            table = np.log1p(np.exp(-np.arange(2049) / 128))
            self.put(tag, dst, a, n, *[self.ref(k) for k in x[1:]], self.store.constant(table))
        elif tag == "Pow":
            exponent = float(self.fixed[x[1]].item())
            require(exponent in (2.0, -0.5))
            self.put("square" if exponent == 2 else "rsqrt", dst, a, n)
        elif tag in ("ReduceMean", "ReduceSum"):
            axes = attrs.get("axes") if len(x) == 1 else self.fixed[x[1]].tolist()
            require(len(axes) == 1)
            outer, k, inner = axis_product(xs[0], axes[0])
            require(outer * inner == n)
            self.put(tag, dst, a, outer, k, inner)
        elif tag == "Softmax":
            outer, k, inner = axis_product(xs[0], attrs.get("axis", -1))
            require(inner == 1 and xs[0] == ys)
            self.put(tag, dst, a, outer, k)
        elif tag == "MatMul":
            m, k = xs[0][-2:]
            batch = prod(xs[0][:-2])
            width = xs[1][-1]
            require(k == xs[1][-2] and m * batch * width == n and prod(xs[1][:-2]) == batch)
            self.put(tag, dst, a, self.ref(x[1]), batch, m, k, width)
        elif tag == "DynamicQuantizeLinear":
            require(len(outputs) == 3 and n == prod(xs[0]))
            self.put("quant", dst, a, self.addr[outputs[1]], self.addr[outputs[2]], n)
        elif tag == "MatMulInteger":
            w = self.fixed[x[1]]
            require(w.dtype == np.int8 and w.ndim == 2 and np.all(self.fixed[x[3]] == 0))
            rows = prod(xs[0][:-1])
            k, width = w.shape
            require(xs[0][-1] == k and rows * width == n and prod(xs[2]) == 1)
            self.put("qmul", dst, a, self.store.constant(w, "i1"), self.ref(x[2]), rows, k, width)
        elif tag == "Conv":
            require(
                len(x) == 3 and xs[0][0] == ys[0] == 1 and all(z == 1 for z in attrs["dilations"])
            )
            axes = len(xs[0]) - 2
            pads = attrs["pads"]
            require(axes in (1, 2) and pads[:axes] == pads[axes:])
            dim = lambda s: (1, s[0]) if axes == 1 else tuple(s)
            ih, iw = dim(xs[0][2:])
            oh, ow = dim(ys[2:])
            kh, kw = dim(xs[1][2:])
            sy, sx = dim(attrs["strides"])
            py, px = (0, pads[0]) if axes == 1 else tuple(pads[:axes])
            ic = xs[0][1]
            oc = ys[1]
            require((ih + 2 * py - kh) // sy + 1 == oh and (iw + 2 * px - kw) // sx + 1 == ow)
            require(xs[1][0] == oc and xs[2] == (oc,))
            depth = attrs["group"] == ic == oc
            require((depth and xs[1][1] == 1) or (attrs["group"] == 1 and xs[1][1] == ic))
            if not depth and kh * kw > 1:
                self.aux = max(self.aux, ic * kh * kw * oh * ow)
            if not depth:
                self.aux = max(self.aux, ic * ih * iw, ic * kh * kw * oh * ow)
            weights = (
                self.ref(x[1])
                if depth
                else self.store.constant(convolution_weights(self.fixed[x[1]]), "u1")
            )
            self.put(
                "depth" if depth else "conv",
                dst,
                a,
                weights,
                self.ref(x[2]),
                ic,
                oc,
                ih,
                iw,
                oh,
                ow,
                kh,
                kw,
                sy,
                sx,
                py * 256 + px,
            )
        else:
            raise ValueError("unexpected operator " + tag)

    def plan(self, name):
        return "static const Step " + name + "[] = {\n" + "\n".join(self.steps) + "\n};\n"


def compile_all(folder, out):
    store = Storage()
    enc = Transform(freeze(checked(folder, "encoder.onnx")), store)
    join = Transform(freeze(checked(folder, "joiner.onnx")), store)
    inputs, outputs = enc.io
    require(len(inputs) == len(outputs) == 39 and enc.trace[0][2] == 4 * 320)
    require(len(join.io[0]) == 2 and join.trace[0][2] == 263)
    header = f"""// Generated by compile_net.py from the checked model.
#define WORK_BYTES {store.top}
#define CONV_WORDS {enc.aux}
#define FEATURES {inputs[0]}
#define EMISSIONS {outputs[0]}
#define JOIN_ENCODER {join.io[0][0]}
#define JOIN_DECODER {join.io[0][1]}
#define JOIN_SCORES {join.io[1][0]}
#define JOIN_BYTES {join.peak}
"""
    header += enc.plan("encode_plan") + join.plan("join_plan")
    header += "static const unsigned feedback[][3]={\n"
    for i, (_, start, count) in enumerate(enc.trace[1:], start=1):
        header += f"  {{{inputs[i]},{start},{count}}},\n"
    header += "};\n"
    (out / "graph.h").write_text(header)
    (out / "constants.bin").write_bytes(store.data)
    # Zig caches assembler units by their input source, which does not
    # necessarily track incbin. Include the content digest in the source too.
    signature = hashlib.sha256(store.data).hexdigest()
    template = Path(__file__).with_name("constants.S").read_text()
    (out / "parameters.S").write_text("/* " + signature + " */\n" + template)
    print(
        "KWS bytes",
        len(store.data),
        "steps",
        len(enc.steps) + len(join.steps),
        "arena",
        store.top,
        "aux floats",
        enc.aux,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--model", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    compile_all(args.model, args.out)
