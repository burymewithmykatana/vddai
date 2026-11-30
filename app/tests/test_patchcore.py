import math
from pathlib import Path

import numpy as np
import pytest
import torch
from torch import nn

from ml import patchcore
from ml.patchcore import (
    FEATURE_DIMENSION,
    PATCH_COUNT,
    PatchCoreError,
    PatchExtractor,
    PatchScorer,
    coreset_indices,
    load_extractor,
)


class SpatialBackbone(nn.Module):
    def __init__(self) -> None:
        super().__init__()
        self.conv1 = nn.Conv2d(3, 3, kernel_size=1)
        self.bn1 = nn.Identity()
        self.relu = nn.Identity()
        self.maxpool = nn.Identity()
        self.layer1 = nn.Identity()
        self.layer2 = ConstantFeatures(128, 28, 2.0)
        self.layer3 = ConstantFeatures(256, 14, 7.0)


class ConstantFeatures(nn.Module):
    def __init__(self, channels: int, side: int, value: float) -> None:
        super().__init__()
        self.channels = channels
        self.side = side
        self.value = value

    def forward(self, images: torch.Tensor) -> torch.Tensor:
        return torch.full(
            (images.shape[0], self.channels, self.side, self.side), self.value
        )


def test_patch_extractor_preserves_grid_and_normalizes_once() -> None:
    backbone = SpatialBackbone()
    seen = []
    backbone.conv1.register_forward_pre_hook(lambda _, args: seen.append(args[0]))
    extractor = PatchExtractor(backbone)
    extractor.train()
    result = extractor(torch.full((1, 3, 224, 224), 0.5))
    assert result.shape == (1, PATCH_COUNT, FEATURE_DIMENSION)
    assert result.dtype == torch.float32 and result.is_contiguous()
    torch.testing.assert_close(result[0, 0], result[0, -1])
    assert (result[:, :, :128] == 2).all()
    assert (result[:, :, 128:] == 7).all()
    assert len(seen) == 1
    torch.testing.assert_close(
        seen[0][0, :, 0, 0],
        (0.5 - torch.tensor(patchcore.IMAGENET_MEAN))
        / torch.tensor(patchcore.IMAGENET_STD),
    )
    assert not extractor.training
    assert all(not parameter.requires_grad for parameter in extractor.parameters())


@pytest.mark.parametrize("fill", [float("nan"), -1.0, 2.0])
def test_patch_extractor_rejects_invalid_inputs(fill: float) -> None:
    with pytest.raises(PatchCoreError, match="NCHW"):
        PatchExtractor(SpatialBackbone())(torch.full((1, 3, 224, 224), fill))


def test_incorrect_weight_checksum_is_rejected_before_loading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def load(*args, **kwargs):
        pytest.fail("The mismatched checkpoint must never reach deserialization.")

    checkpoint = tmp_path / "weights.bin"
    checkpoint.write_bytes(b"wrong")
    monkeypatch.setattr(torch, "load", load)
    with pytest.raises(PatchCoreError, match="checksum"):
        load_extractor(checkpoint)


def test_coreset_starts_at_first_row_caps_size_and_breaks_ties() -> None:
    features = np.zeros((1028, FEATURE_DIMENSION), dtype=np.float32)
    features[1026, 0] = 5.0
    features[1027, 0] = 5.0
    selected = coreset_indices(features)
    assert selected.shape == (1024,)
    assert selected[:4].tolist() == [0, 1026, 1, 2]
    assert np.unique(selected).size == len(selected)
    np.testing.assert_array_equal(coreset_indices(features), selected)


def test_patch_score_uses_euclidean_max_and_support_reweighting() -> None:
    bank = np.zeros((2, FEATURE_DIMENSION), dtype=np.float32)
    bank[1, 0] = 5.0
    patches = torch.zeros(PATCH_COUNT, FEATURE_DIMENSION)
    patches[347, 0] = 2.0
    assert PatchScorer(bank[:1]).score(patches) == 2.0
    assert PatchScorer(bank).score(patches) == pytest.approx(2.0 / (1 + math.exp(-1)))
    assert PatchScorer(bank).score(torch.zeros_like(patches)) == 0.0


def test_scorer_rejects_corrupt_features() -> None:
    with pytest.raises(PatchCoreError, match="finite"):
        PatchScorer(np.full((2, FEATURE_DIMENSION), np.inf, dtype=np.float32))
    scorer = PatchScorer(np.zeros((1, FEATURE_DIMENSION), dtype=np.float32))
    with pytest.raises(PatchCoreError, match="query"):
        scorer.score(torch.zeros(PATCH_COUNT - 1, FEATURE_DIMENSION))
