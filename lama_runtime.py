import sys
import typing

import numpy as np
import torch

from release_paths import RUNTIME


ASSETS = RUNTIME / "lama-probe" / "assets"
UPSTREAM = ASSETS / "upstream"
CHECKPOINT = ASSETS / "big-lama" / "models" / "best.ckpt"


def configure_torch_runtime(device):
    torch.set_num_threads(4)
    if torch.device(device).type == "cuda":
        torch.backends.fp32_precision = "ieee"
        torch.backends.cuda.matmul.fp32_precision = "ieee"
        torch.backends.cudnn.fp32_precision = "ieee"


def training_mapping(*_):
    return {}


def load_model(device):
    sys.path.insert(0, str(UPSTREAM))
    from saicinpainting.training.modules.ffc import FFCResNetGenerator

    # Big LaMa preset from configs/training/big-lama.yaml, with references resolved.
    model = FFCResNetGenerator(
        input_nc=4, output_nc=3, ngf=64, n_downsampling=3, n_blocks=18,
        add_out_act="sigmoid",
        init_conv_kwargs={"ratio_gin": 0, "ratio_gout": 0, "enable_lfu": False},
        downsample_conv_kwargs={"ratio_gin": 0, "ratio_gout": 0, "enable_lfu": False},
        resnet_conv_kwargs={"ratio_gin": 0.75, "ratio_gout": 0.75, "enable_lfu": False},
    )
    # The original archive also stores training metadata. Restore those records
    # into inert classes, and load the actual tensors with the restricted loader.
    training_types = (
        "pytorch_lightning.callbacks.model_checkpoint.ModelCheckpoint",
        "omegaconf.base.ContainerMetadata",
        "omegaconf.base.Metadata",
        "omegaconf.dictconfig.DictConfig",
        "omegaconf.listconfig.ListConfig",
        "omegaconf.nodes.AnyNode",
    )
    placeholders = [(type(path.rsplit(".", 1)[-1], (), {}), path) for path in training_types]
    with torch.serialization.safe_globals([
        dict, list, int, typing.Any, (training_mapping, "collections.defaultdict"), *placeholders,
    ]):
        state = torch.load(CHECKPOINT, map_location="cpu", weights_only=True)["state_dict"]
    generator = {key.removeprefix("generator."): value for key, value in state.items()
                 if key.startswith("generator.")}
    model.load_state_dict(generator, strict=True)
    model = model.eval().to(device)
    return lambda image, mask: model(torch.cat((image * (1 - mask), mask), dim=1))


@torch.inference_mode()
def predict_crop(model, rgb, mask, device):
    tensor = torch.from_numpy(rgb.transpose(2, 0, 1).copy()).unsqueeze(0).to(device, torch.float32) / 255
    mask_tensor = torch.from_numpy(mask.astype(np.float32, copy=False)[None, None]).to(device)
    result = model(tensor, mask_tensor)[0].permute(1, 2, 0).cpu().numpy()
    if not np.isfinite(result).all():
        raise ValueError("LaMa produced non-finite values")
    return (result.clip(0, 1) * 255).round().astype(np.uint8)
