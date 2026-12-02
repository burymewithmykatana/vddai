"""Frozen CPU PatchCore representation, coreset, and image scoring."""

from hashlib import sha256
from io import BytesIO
from pathlib import Path

import numpy as np
import torch
from torch import Tensor, nn
from torch.nn.functional import avg_pool2d, interpolate
from torchvision.models import resnet18

from app.contracts.inference import PREPROCESSING_SCHEMA_VERSION
from ml.feature_extractor import IMAGENET_MEAN, IMAGENET_STD
from ml.select_threshold import DEFAULT_QUANTILE
from ml.threshold_selector import QUANTILE_METHOD, THRESHOLD_POLICY_NAME

WEIGHTS_REVISION = "b9c542640ca04a6acab6e1ecff124a2d6ef1951d"
WEIGHTS_SOURCE = (
    f"https://huggingface.co/timm/resnet18.a1_in1k/resolve/{WEIGHTS_REVISION}"
    "/pytorch_model.bin"
)
WEIGHTS_SHA256 = (
    "sha256:1d92fca7bc19313523ad23dff7f89800791baa592f40366537a829bd436e5e14"
)
IMAGE_SIZE = 224
PATCH_GRID = 28
PATCH_COUNT = PATCH_GRID**2
FEATURE_DIMENSION = 384
CORESET_CAP = 1024
PROJECTION_DIMENSION = 32
PROJECTION_SEED = 42
SUPPORT_NEIGHBORS = 9
QUERY_CHUNK_SIZE = 128
CPU_THREADS = 2
INTEROP_THREADS = 1


class PatchCoreError(ValueError):
    """A PatchCore input or artifact violates the offline candidate contract."""


def effective_parameters() -> dict[str, object]:
    return {
        "algorithm": "patchcore.resnet18_cpu.v1",
        "extractor": {
            "name": "torchvision.resnet18",
            "weights": "timm/resnet18.a1_in1k",
            "weights_revision": WEIGHTS_REVISION,
            "weights_source": WEIGHTS_SOURCE,
            "weights_sha256": WEIGHTS_SHA256,
            "weights_license": "Apache-2.0",
            "layers": ["layer2", "layer3"],
            "normalization_mean": list(IMAGENET_MEAN),
            "normalization_std": list(IMAGENET_STD),
            "pooling": {
                "kernel": 3,
                "stride": 1,
                "padding": 1,
                "count_include_pad": False,
            },
            "alignment": {"mode": "bilinear", "align_corners": False},
            "patch_grid": [PATCH_GRID, PATCH_GRID],
            "feature_dimension": FEATURE_DIMENSION,
            "dtype": "float32",
        },
        "preprocessing": {
            "schema_version": PREPROCESSING_SCHEMA_VERSION,
            "image_size": [IMAGE_SIZE, IMAGE_SIZE],
        },
        "coreset": {
            "algorithm": "greedy_farthest_first",
            "capacity": CORESET_CAP,
            "projection": "pcg64_gaussian_scaled_by_sqrt_dimension",
            "dimension": PROJECTION_DIMENSION,
            "seed": PROJECTION_SEED,
            "first_and_ties": "manifest_then_row_major_order",
        },
        "scorer": {
            "distance": "euclidean",
            "neighbors": 1,
            "aggregation": "maximum_patch_distance_with_support_reweighting",
            "support_neighbors": SUPPORT_NEIGHBORS,
            "query_chunk_size": QUERY_CHUNK_SIZE,
            "direction": "higher_is_more_anomalous",
        },
        "threshold": {
            "policy": THRESHOLD_POLICY_NAME,
            "method": QUANTILE_METHOD,
            "quantile": DEFAULT_QUANTILE,
            "rule": "score > threshold",
        },
        "execution": {
            "device": "cpu",
            "batch_size": 1,
            "cpu_threads": CPU_THREADS,
            "interop_threads": INTEROP_THREADS,
        },
    }


def verified_checkpoint(path: Path) -> bytes:
    try:
        with path.open("rb") as handle:
            data = handle.read(50_000_001)
    except OSError as exc:
        raise PatchCoreError("PatchCore checkpoint could not be read.") from exc
    if len(data) > 50_000_000 or "sha256:" + sha256(data).hexdigest() != WEIGHTS_SHA256:
        raise PatchCoreError("PatchCore checkpoint checksum does not match.")
    return data


class PatchExtractor(nn.Module):
    """Preserve local ResNet-18 layer2 and layer3 features for each image."""

    def __init__(self, backbone: nn.Module) -> None:
        super().__init__()
        self.backbone = backbone.cpu()
        self.register_buffer(
            "mean", torch.tensor(IMAGENET_MEAN, dtype=torch.float32).view(1, 3, 1, 1)
        )
        self.register_buffer(
            "std", torch.tensor(IMAGENET_STD, dtype=torch.float32).view(1, 3, 1, 1)
        )
        self.requires_grad_(False)
        self.eval()

    @torch.inference_mode()
    def forward(self, images: Tensor) -> Tensor:
        if (
            images.ndim != 4
            or images.shape[0] == 0
            or images.shape[1:] != (3, IMAGE_SIZE, IMAGE_SIZE)
            or images.dtype != torch.float32
            or images.device.type != "cpu"
            or not torch.isfinite(images).all()
            or images.amin() < 0
            or images.amax() > 1
        ):
            raise PatchCoreError("Expected finite CPU NCHW float32 images in [0, 1].")
        self.eval()
        trunk = self.backbone
        features = trunk.maxpool(
            trunk.relu(trunk.bn1(trunk.conv1((images - self.mean) / self.std)))
        )
        layer2 = trunk.layer2(trunk.layer1(features))
        layer3 = trunk.layer3(layer2)
        pooled2 = avg_pool2d(layer2, 3, stride=1, padding=1, count_include_pad=False)
        pooled3 = avg_pool2d(layer3, 3, stride=1, padding=1, count_include_pad=False)
        aligned = interpolate(
            pooled3, size=pooled2.shape[-2:], mode="bilinear", align_corners=False
        )
        patches = torch.cat((pooled2, aligned), dim=1).flatten(2).transpose(1, 2)
        if patches.shape[1:] != (PATCH_COUNT, FEATURE_DIMENSION) or not (
            torch.isfinite(patches).all()
        ):
            raise PatchCoreError("PatchCore feature shape or values are invalid.")
        return patches.contiguous()


def load_extractor(path: Path) -> PatchExtractor:
    return extractor_from_verified_checkpoint(verified_checkpoint(path))


def extractor_from_verified_checkpoint(data: bytes) -> PatchExtractor:
    try:
        state = torch.load(BytesIO(data), weights_only=True, map_location="cpu")
        backbone = resnet18(weights=None)
        backbone.load_state_dict(state, strict=True)
    except (TypeError, ValueError, RuntimeError) as exc:
        raise PatchCoreError(
            "Pinned checkpoint is incompatible with ResNet-18."
        ) from exc
    return PatchExtractor(backbone)


def _validate_bank(features: np.ndarray) -> None:
    if (
        features.ndim != 2
        or features.shape[0] == 0
        or features.shape[1] != FEATURE_DIMENSION
        or features.dtype != np.float32
        or not np.isfinite(features).all()
    ):
        raise PatchCoreError("Expected a nonempty finite float32 matrix of patches.")


def coreset_indices(features: np.ndarray) -> np.ndarray:
    """Select row indices in stable farthest-first order after projection."""
    _validate_bank(features)
    generator = np.random.Generator(np.random.PCG64(PROJECTION_SEED))
    projection = generator.standard_normal(
        (FEATURE_DIMENSION, PROJECTION_DIMENSION), dtype=np.float32
    )
    projection /= np.float32(np.sqrt(PROJECTION_DIMENSION))
    projected = features @ projection
    if not np.isfinite(projected).all():
        raise PatchCoreError("PatchCore projection produced non-finite features.")
    closest = np.full(len(projected), np.inf, dtype=np.float32)
    difference = np.empty_like(projected)
    distance = np.empty_like(closest)
    selected = np.empty(min(CORESET_CAP, len(projected)), dtype=np.int64)
    index = 0
    for slot in range(len(selected)):
        selected[slot] = index
        np.subtract(projected, projected[index], out=difference)
        np.einsum("ij,ij->i", difference, difference, out=distance)
        if not np.isfinite(distance).all():
            raise PatchCoreError("PatchCore projection distances are non-finite.")
        np.minimum(closest, distance, out=closest)
        closest[index] = -np.inf
        index = int(np.argmax(closest))
    return selected


class PatchScorer:
    """Score one image against a validated immutable full-dimensional bank."""

    def __init__(self, features: np.ndarray) -> None:
        _validate_bank(features)
        if len(features) > CORESET_CAP:
            raise PatchCoreError("PatchCore bank exceeds the configured capacity.")
        self.bank = torch.from_numpy(np.ascontiguousarray(features)).clone()

    @torch.inference_mode()
    def score(self, patches: Tensor) -> float:
        if (
            patches.shape != (PATCH_COUNT, FEATURE_DIMENSION)
            or patches.dtype != torch.float32
            or patches.device.type != "cpu"
            or not torch.isfinite(patches).all()
        ):
            raise PatchCoreError("Invalid PatchCore query patches.")
        raw_score = -1.0
        for start in range(0, PATCH_COUNT, QUERY_CHUNK_SIZE):
            distances = torch.cdist(
                patches[start : start + QUERY_CHUNK_SIZE],
                self.bank,
                compute_mode="donot_use_mm_for_euclid_dist",
            )
            nearest_distances, matches = distances.min(dim=1)
            index = int(nearest_distances.argmax())
            score = float(nearest_distances[index])
            if score > raw_score:
                raw_score = score
                query = patches[start + index]
                match = int(matches[index])

        if not np.isfinite(raw_score) or raw_score < 0:
            raise PatchCoreError("PatchCore produced a non-finite score.")
        if len(self.bank) == 1:
            return raw_score

        center_distances = torch.linalg.vector_norm(self.bank - self.bank[match], dim=1)
        neighbors = torch.argsort(center_distances, stable=True)
        neighbors = neighbors[neighbors != match][: SUPPORT_NEIGHBORS - 1]
        support_distances = torch.linalg.vector_norm(
            self.bank[neighbors].to(torch.float64) - query.to(torch.float64), dim=1
        )
        weights = torch.cat(
            (support_distances.new_tensor([raw_score]), support_distances)
        )
        return raw_score * float(1 - torch.softmax(weights, dim=0)[0])
