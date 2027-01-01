"""Prepare the exact decoder used by this model. No generic graph importer."""

from pathlib import Path

import numpy as np
import onnx
from compile_net import checked, require


def extract(model, folder):
    graph = onnx.load(checked(model, "decoder.onnx")).graph
    dims = {
        "decoder.embedding.weight": (263, 320),
        "decoder.conv.weight": (320, 4, 2),
        "decoder_proj.weight": (320, 320),
        "decoder_proj.bias": (320,),
    }
    tensors = {t.name: onnx.numpy_helper.to_array(t) for t in graph.initializer}
    require(tensors.keys() == dims.keys())
    with (folder / "alias_weights.bin").open("xb") as stream:
        for key, shape in dims.items():
            v = tensors[key]
            require(v.shape == shape and v.dtype == np.float32 and np.isfinite(v).all())
            stream.write(v.astype("<f4").tobytes())
    source = Path(__file__).with_name("constants.S").read_text()
    (folder / "alias_weights.S").write_text(
        source.replace("os_parameters", "os_alias_weights").replace(
            "constants.bin", "alias_weights.bin"
        )
    )
