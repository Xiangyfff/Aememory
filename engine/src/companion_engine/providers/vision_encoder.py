"""DINOv2-Small image features for the local character gallery."""

from hashlib import file_digest
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

DIMENSION = 384
MEAN = np.asarray((0.485, 0.456, 0.406), dtype=np.float32)
STD = np.asarray((0.229, 0.224, 0.225), dtype=np.float32)


def unit_vector(values) -> np.ndarray:
    vector = np.asarray(values, dtype="<f4")
    if vector.shape != (DIMENSION,) or not np.isfinite(vector).all():
        raise ValueError("Invalid DINOv2-Small feature")
    norm = np.linalg.norm(vector)
    if not np.isfinite(norm) or norm <= 0:
        raise ValueError("Empty DINOv2-Small feature")
    return vector / norm


class DinoV2Encoder:
    def __init__(self, path: Path):
        import onnxruntime as ort

        with path.open("rb") as model:
            self.version = "dinov2-small/cls/pad224-v1/" + file_digest(model, "sha256").hexdigest()
        options = ort.SessionOptions()
        options.intra_op_num_threads = 4
        options.inter_op_num_threads = 1
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.session = ort.InferenceSession(str(path), sess_options=options, providers=["CPUExecutionProvider"])

    def encode(self, image: Image.Image) -> np.ndarray:
        return self.encode_batch((image,))[0]

    def encode_batch(self, images: tuple[Image.Image, ...]) -> list[np.ndarray]:
        # Letterbox the crop so full-body views keep their head and feet.
        squares = [
            ImageOps.pad(image.convert("RGB"), (224, 224), Image.Resampling.BICUBIC, color=(124, 116, 104))
            for image in images
        ]
        pixels = (np.stack(squares).astype(np.float32) / 255 - MEAN) / STD
        (tokens,) = self.session.run(["last_hidden_state"], {"pixel_values": pixels.transpose(0, 3, 1, 2)})
        return [unit_vector(token) for token in tokens[:, 0]]
