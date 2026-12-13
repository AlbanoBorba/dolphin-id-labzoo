"""Unit tests for gallery matching, DB index rebuild, Unicode I/O, and corrupt crop handling."""
import json
from pathlib import Path

import numpy as np
import pytest
import torch
from sqlmodel import Session

from app.models.catalog import CatalogCrop, CatalogImage
from app.services.detection import _read_image_unicode, _write_image_unicode
from app.services.gallery import GalleryData, GalleryEntry, GalleryService
from app.services import identification


def _unit_vec(index: int, dim: int = 8) -> np.ndarray:
    v = np.zeros(dim, dtype=np.float32)
    v[index] = 1.0
    return v


def test_find_matches_does_not_truncate_when_top_individual_has_many_crops():
    """Even if #1 has 20 gallery crops, Top-5 must still return 5 distinct individuals."""
    svc = GalleryService()
    entries = []
    embs = []
    labels = []
    individuals: dict[str, list[int]] = {}

    # 20 crops for #1 with highest similarity to query [1, 0, ...]
    for i in range(20):
        vec = np.array([0.99, 0.01 * (i % 3), 0, 0, 0, 0, 0, 0], dtype=np.float32)
        vec /= np.linalg.norm(vec)
        entries.append(GalleryEntry(label="#1", embedding=vec, image_path=f"id1_{i}.jpg"))
        embs.append(torch.tensor(vec))
        labels.append("#1")
        individuals.setdefault("#1", []).append(len(entries) - 1)

    # 4 other distinct individuals with descending similarities
    others = [
        ("#2", [0.85, 0.52, 0, 0, 0, 0, 0, 0]),
        ("#3", [0.75, 0, 0.66, 0, 0, 0, 0, 0]),
        ("#4", [0.65, 0, 0, 0.76, 0, 0, 0, 0]),
        ("#5", [0.55, 0, 0, 0, 0.83, 0, 0, 0]),
        ("#6", [0.40, 0, 0, 0, 0, 0.91, 0, 0]),
    ]
    for label, raw in others:
        vec = np.array(raw, dtype=np.float32)
        vec /= np.linalg.norm(vec)
        entries.append(GalleryEntry(label=label, embedding=vec, image_path=f"{label}.jpg"))
        embs.append(torch.tensor(vec))
        labels.append(label)
        individuals.setdefault(label, []).append(len(entries) - 1)

    svc._gallery = GalleryData(
        entries=entries,
        embeddings_tensor=torch.stack(embs),
        labels=labels,
        individuals=individuals,
    )

    query = torch.tensor(_unit_vec(0, dim=8))
    matches = svc.find_matches(query, top_k=5)
    assert len(matches) == 5
    assert [m["id"] for m in matches] == ["#1", "#2", "#3", "#4", "#5"]


def test_find_matches_deterministic_tie_break_by_label():
    svc = GalleryService()
    vec = _unit_vec(0, dim=4)
    svc._gallery = GalleryData(
        entries=[
            GalleryEntry(label="#9", embedding=vec, image_path="a.jpg"),
            GalleryEntry(label="#2", embedding=vec, image_path="b.jpg"),
        ],
        embeddings_tensor=torch.stack([torch.tensor(vec), torch.tensor(vec)]),
        labels=["#9", "#2"],
        individuals={"#9": [0], "#2": [1]},
    )
    matches = svc.find_matches(torch.tensor(vec), top_k=2)
    assert [m["id"] for m in matches] == ["#2", "#9"]


def test_rebuild_index_from_db_excludes_unclassified_crops(session: Session):
    classified_img = CatalogImage(individual_label="#10", original_image_path="ok.jpg")
    unclassified_img = CatalogImage(individual_label=None, original_image_path="unclass.jpg")
    session.add(classified_img)
    session.add(unclassified_img)
    session.commit()
    session.refresh(classified_img)
    session.refresh(unclassified_img)

    session.add(CatalogCrop(
        catalog_image_id=classified_img.id,
        crop_path="ok_crop.jpg",
        embedding_json=json.dumps([1.0, 0.0, 0.0, 0.0]),
    ))
    session.add(CatalogCrop(
        catalog_image_id=unclassified_img.id,
        crop_path="unclass_crop.jpg",
        embedding_json=json.dumps([1.0, 0.0, 0.0, 0.0]),
    ))
    session.commit()

    svc = GalleryService()
    stats = svc.rebuild_index_from_db(session)
    assert stats["total_entries"] == 1
    assert stats["total_individuals"] == 1
    assert stats["skipped_incompatible"] == 0
    assert svc.gallery.labels == ["#10"]

    idx_status = svc.get_index_status(session)
    assert idx_status["indexed"] == 1
    assert idx_status["total_in_db"] == 1
    assert idx_status["unclassified_in_db"] == 1
    assert idx_status["needs_rebuild"] is False


def test_unicode_image_read_and_write_roundtrip(tmp_path: Path):
    unicode_dir = tmp_path / "catálogo_identificação_ção"
    unicode_dir.mkdir(parents=True)
    img_path = unicode_dir / "boto_nadadeira_é.jpg"

    img = np.full((64, 96, 3), 120, dtype=np.uint8)
    _write_image_unicode(img_path, img)
    assert img_path.exists()

    loaded = _read_image_unicode(img_path)
    assert loaded is not None
    assert loaded.shape == (64, 96, 3)


def test_extract_embeddings_batch_rejects_unreadable_crop(tmp_path: Path, monkeypatch):
    bad_file = tmp_path / "corrupt.jpg"
    bad_file.write_bytes(b"not a valid jpeg")

    class DummyModel:
        def __call__(self, batch):
            return torch.ones((batch.shape[0], 4))

    monkeypatch.setattr(identification, "_get_model", lambda: (DummyModel(), torch.device("cpu")))

    with pytest.raises(ValueError, match="unreadable crop image"):
        identification.extract_embeddings_batch([bad_file])
