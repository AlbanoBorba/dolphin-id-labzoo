"""
DolphinID — Pluggable identification service (embedding extraction).

Supports declarative extractor selection via settings.extractor_name while
enforcing each model's native preprocessing contract (Invariant I-17):
  - "v5": EfficientNet-B0 + ArcFace checkpoint (512-d, center_crop_224)
  - "miewid": MiewID-msv3 external foundational model (2048-d, resize_direct_440)

Never substitutes unreadable crops with black/zero tensors (Invariant I-28).
"""
from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from pathlib import Path

import torch
import torch.nn.functional as F
from PIL import Image
from torchvision import transforms

from app.config import settings

logger = logging.getLogger(__name__)

# Native transforms per checkpoint contract (I-17)
_V5_TRANSFORM = transforms.Compose([
    transforms.Resize(256),
    transforms.CenterCrop(224),
    transforms.ToTensor(),
    transforms.Normalize([0.485, 0.456, 0.406], [0.229, 0.224, 0.225]),
])

_MIEWID_TRANSFORM = transforms.Compose([
    transforms.Resize((440, 440)),
    transforms.ToTensor(),
    transforms.Normalize([0.485, 0.456, 0.406], [0.229, 0.224, 0.225]),
])

# Backwards-compatible alias for tests/callers inspecting the v5 transform
_transform = _V5_TRANSFORM


class BaseEmbeddingExtractor(ABC):
    """Abstract interface for DolphinID Re-ID embedding extractors."""

    name: str
    embedding_dim: int
    preprocess_name: str
    transform: transforms.Compose

    @abstractmethod
    def _get_model(self) -> tuple[torch.nn.Module, torch.device]:
        """Lazy-load and return (model, device)."""

    @abstractmethod
    def unload(self) -> None:
        """Unload model weights and release GPU memory."""

    def _load_rgb_tensor(self, image_path: str | Path) -> torch.Tensor:
        try:
            with Image.open(str(image_path)) as raw_img:
                img = raw_img.convert("RGB")
            return self.transform(img)
        except Exception as e:
            raise ValueError(f"Could not load unreadable crop image {image_path}: {e}") from e

    def _forward_embeddings(self, model: torch.nn.Module, batch: torch.Tensor) -> torch.Tensor:
        out = model(batch)
        if isinstance(out, dict):
            out = out.get("embeddings", out.get("last_hidden_state"))
        elif isinstance(out, (tuple, list)):
            out = out[0]
        return F.normalize(out.float(), p=2, dim=1)

    def extract_embedding(self, image_path: str | Path) -> torch.Tensor:
        model, device = self._get_model()
        img_tensor = self._load_rgb_tensor(image_path).unsqueeze(0).to(device)
        with torch.no_grad():
            embedding = self._forward_embeddings(model, img_tensor)
        return embedding.squeeze(0).cpu()

    def extract_embeddings_batch(
        self, image_paths: list[str | Path], batch_size: int = 16
    ) -> list[torch.Tensor]:
        model, device = self._get_model()
        embeddings: list[torch.Tensor] = []
        for i in range(0, len(image_paths), batch_size):
            batch_paths = image_paths[i : i + batch_size]
            batch_tensors = [self._load_rgb_tensor(p) for p in batch_paths]
            batch = torch.stack(batch_tensors).to(device)
            with torch.no_grad():
                emb = self._forward_embeddings(model, batch)
            for j in range(emb.shape[0]):
                embeddings.append(emb[j].cpu())
        return embeddings


class V5EfficientNetExtractor(BaseEmbeddingExtractor):
    """Legacy local EfficientNet-B0 + ArcFace checkpoint (v5)."""

    name = "v5"
    embedding_dim = 512
    preprocess_name = "center_crop_224"
    transform = _V5_TRANSFORM

    def __init__(self) -> None:
        self._model = None
        self._device = None

    def _get_model(self):
        if self._model is None:
            from ml.module import DolphinReIDLightningModule

            ckpt_path = settings.model_checkpoint
            if not ckpt_path.exists():
                raise FileNotFoundError(f"Model checkpoint not found: {ckpt_path}")

            self._device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
            logger.info("Loading v5 model from %s on %s...", ckpt_path, self._device)

            wrapper = DolphinReIDLightningModule.load_from_checkpoint(
                str(ckpt_path), map_location=self._device, strict=False
            )
            self._model = wrapper.model
            self._model.eval()
            self._model.to(self._device)
            logger.info("v5 model loaded successfully.")
        return self._model, self._device

    def unload(self) -> None:
        if self._model is not None:
            del self._model
            self._model = None
            if self._device and self._device.type == "cuda":
                torch.cuda.empty_cache()
            self._device = None
            logger.info("v5 model unloaded.")


class MiewIDExtractor(BaseEmbeddingExtractor):
    """External multispecies foundational model (conservationxlabs/miewid-msv3)."""

    name = "miewid"
    embedding_dim = 2048
    preprocess_name = "resize_direct_440"
    transform = _MIEWID_TRANSFORM

    def __init__(self) -> None:
        self._model = None
        self._device = None

    def _get_model(self):
        if self._model is None:
            try:
                from transformers import AutoModel
            except ImportError as exc:
                raise RuntimeError(
                    "MiewID extractor requires 'transformers' (and 'timm') installed."
                ) from exc

            self._device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
            source = str(settings.miewid_weights_path) if settings.miewid_weights_path else settings.miewid_model_id
            logger.info("Loading MiewID model from %s on %s...", source, self._device)

            model = AutoModel.from_pretrained(source, trust_remote_code=True)
            model.eval()
            model.to(self._device)
            self._model = model
            logger.info("MiewID model loaded successfully.")
        return self._model, self._device

    def unload(self) -> None:
        if self._model is not None:
            del self._model
            self._model = None
            if self._device and self._device.type == "cuda":
                torch.cuda.empty_cache()
            self._device = None
            logger.info("MiewID model unloaded.")


_extractors: dict[str, BaseEmbeddingExtractor] = {
    "v5": V5EfficientNetExtractor(),
    "miewid": MiewIDExtractor(),
}


def get_extractor(name: str | None = None) -> BaseEmbeddingExtractor:
    """Return the configured embedding extractor instance."""
    key = (name or settings.extractor_name).strip().lower()
    if key not in _extractors:
        raise ValueError(
            f"Unsupported extractor '{key}'. Supported extractors: {sorted(_extractors.keys())}"
        )
    return _extractors[key]


def get_active_extractor_info() -> dict[str, str | int]:
    """Return metadata for the currently active extractor."""
    ext = get_extractor()
    return {
        "name": ext.name,
        "embedding_dim": ext.embedding_dim,
        "preprocess_name": ext.preprocess_name,
    }


def _get_model():
    """Backwards-compatible hook returning the active extractor's (model, device)."""
    return get_extractor()._get_model()


def unload_model() -> None:
    """Explicitly unload all cached identification models to free VRAM."""
    for ext in _extractors.values():
        ext.unload()


def extract_embedding(image_path: str | Path) -> torch.Tensor:
    """Extract a normalized embedding vector using the configured extractor."""
    return get_extractor().extract_embedding(image_path)


def extract_embeddings_batch(
    image_paths: list[str | Path], batch_size: int = 16
) -> list[torch.Tensor]:
    """Extract normalized embeddings in batches; fails fast on unreadable crops (I-28)."""
    ext = get_extractor()
    model, device = _get_model()
    embeddings: list[torch.Tensor] = []
    for i in range(0, len(image_paths), batch_size):
        batch_paths = image_paths[i : i + batch_size]
        batch_tensors = [ext._load_rgb_tensor(p) for p in batch_paths]
        batch = torch.stack(batch_tensors).to(device)
        with torch.no_grad():
            emb = ext._forward_embeddings(model, batch)
        for j in range(emb.shape[0]):
            embeddings.append(emb[j].cpu())
    return embeddings
