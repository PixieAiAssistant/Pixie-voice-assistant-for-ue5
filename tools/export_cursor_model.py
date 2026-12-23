"""Builds the icon detector of the cursor control: Microsoft OmniParser v3 (`icon_detect_v3`, MIT) -> ONNX.

Run by .github/workflows/cursor-model.yml. The source file is pinned by its SHA-256, so the published model is always made
from Microsoft's own weights. The graph takes the picture as it is in memory (uint8, 1 x H x W x 3, RGB, sides divisible
by 32), so the app needs neither PyTorch nor NumPy.

    python export_cursor_model.py model.pt pixie-icon-detector.onnx
"""

import hashlib
import sys

import numpy as np
import onnx
import torch
from onnx import TensorProto, helper, numpy_helper

SOURCE_SHA256 = "11c6cbb77f22569fab22d86c76407a83ec81ab89dbfe28279854822d6e3fb00c"


class Detector(torch.nn.Module):
    def __init__(self, net):
        super().__init__()
        self.net = net

    def forward(self, image):
        return tuple(self.net(image.permute(0, 3, 1, 2).to(torch.float32) / 255.0))


def halve(model):
    """Half the download: the weights are stored in 16 bits and cast back to 32 when the model is loaded (the runtime
    folds these casts), so it computes in 32 bits on every processor and graphics card."""
    casts = []
    for tensor in model.graph.initializer:
        if tensor.data_type != TensorProto.FLOAT or np.prod(tensor.dims) < 256:
            continue
        name, values = tensor.name, numpy_helper.to_array(tensor)
        tensor.CopyFrom(numpy_helper.from_array(values.astype(np.float16), name + "_f16"))
        casts.append(helper.make_node("Cast", [name + "_f16"], [name], name=name + "_cast", to=TensorProto.FLOAT))
    nodes = list(model.graph.node)
    del model.graph.node[:]
    model.graph.node.extend(casts + nodes)
    return model


def main(source: str, target: str) -> None:
    with open(source, "rb") as f:
        digest = hashlib.sha256(f.read()).hexdigest()
    if digest != SOURCE_SHA256:
        raise SystemExit(f"unexpected model file: {digest}")
    with open(source, "rb") as f:                  # a file object: torch cannot open a path with non-ASCII letters
        net = torch.jit.load(f, map_location="cpu").eval().float()
    example = torch.zeros(1, 640, 640, 3, dtype=torch.uint8)
    names = ["cls8", "box8", "cls16", "box16", "cls32", "box32"]
    with torch.no_grad():
        traced = torch.jit.trace(Detector(net), example, check_trace=False)
        torch.onnx.export(traced, (example,), target, input_names=["image"], output_names=names, opset_version=17,
                          dynamic_axes={"image": {1: "h", 2: "w"}, **{n: {2: "gh", 3: "gw"} for n in names}},
                          dynamo=False)
    model = halve(onnx.load(target))
    model.producer_name = "pixie"
    model.doc_string = ("Converted from microsoft/OmniParser-v2.0 icon_detect_v3 (MIT License, Copyright (c) Microsoft "
                        "Corporation). https://huggingface.co/microsoft/OmniParser-v2.0")
    onnx.checker.check_model(model)
    onnx.save(model, target)


if __name__ == "__main__":
    main(*sys.argv[1:3])
