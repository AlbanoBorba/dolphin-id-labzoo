"""Unit tests for pluggable extractors (I-17), mixed-vector protection, re-extraction, and open-set rejection hook."""
import json
from pathlib import Path

import pytest
import torch
from PIL import Image
from sqlmodel import Session, select

from app.config import settings
from app.models.catalog import CatalogCrop, CatalogImage
from app.models.result import Crop, ProcessingResult
from app.models.session import ProcessingSession
from app.services import detection, identification, pipeline
from app.services.gallery import GalleryService, gallery_service


def test_extractor_registry_and_native_preprocessing_contract():
    v5 = identification.get_extractor("v5")
    assert v5.embedding_dim == 512
    assert v5.preprocess_name == "center_crop_224"

    miewid = identification.get_extractor("miewid")
    assert miewid.embedding_dim == 2048
    assert miewid.preprocess_name == "resize_direct_440"

    with pytest.raises(ValueError, match="Unsupported extractor"):
        identification.get_extractor("unknown_backbone")


def test_rebuild_index_blocks_mixed_extractor_vectors_and_reextract_migrates(
    session: Session, tmp_path: Path, monkeypatch
):
    crop_v5_path = tmp_path / "crop_v5.jpg"
    crop_mw_path = tmp_path / "crop_mw.jpg"
    Image.new("RGB", (64, 64), color=(10, 50, 90)).save(crop_v5_path, format="JPEG")
    Image.new("RGB", (64, 64), color=(90, 50, 10)).save(crop_mw_path, format="JPEG")

    ci1 = CatalogImage(individual_label="#1", original_image_path=str(crop_v5_path))
    ci2 = CatalogImage(individual_label="#2", original_image_path=str(crop_mw_path))
    session.add(ci1)
    session.add(ci2)
    session.commit()
    session.refresh(ci1)
    session.refresh(ci2)

    session.add(CatalogCrop(
        catalog_image_id=ci1.id,
        crop_path=str(crop_v5_path),
        embedding_json=json.dumps([1.0, 0.0, 0.0, 0.0]),
        extractor_name="v5",
        embedding_dim=4,
    ))
    session.add(CatalogCrop(
        catalog_image_id=ci2.id,
        crop_path=str(crop_mw_path),
        embedding_json=json.dumps([0.0] * 8),
        extractor_name="miewid",
        embedding_dim=8,
    ))
    session.commit()

    # Under v5, only the v5 crop is indexed; the miewid crop is skipped safely
    monkeypatch.setattr(settings, "extractor_name", "v5")
    svc = GalleryService()
    stats = svc.rebuild_index_from_db(session)
    assert stats["total_entries"] == 1
    assert stats["skipped_incompatible"] == 1
    assert svc.gallery.labels == ["#1"]

    status = svc.get_index_status(session)
    assert status["extractor_name"] == "v5"
    assert status["incompatible_in_db"] == 1

    # Switch to miewid and re-extract catalog embeddings -> both migrate cleanly
    monkeypatch.setattr(settings, "extractor_name", "miewid")
    monkeypatch.setattr(
        identification,
        "extract_embedding",
        lambda _p: torch.tensor([1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0], dtype=torch.float32),
    )
    reext = svc.reextract_catalog_embeddings(session)
    assert reext["updated_crops"] == 2
    assert reext["failed_crops"] == 0
    assert reext["index_stats"]["total_entries"] == 2
    assert reext["index_stats"]["skipped_incompatible"] == 0


def test_pipeline_sets_aspect_ratio_and_rejection_threshold_hook(
    session: Session, tmp_path: Path, monkeypatch
):
    sess = ProcessingSession(name="OpenSetTest", year=2026, source_dir=str(tmp_path), status="processing")
    session.add(sess)
    session.commit()
    session.refresh(sess)

    orig = tmp_path / "photo.jpg"
    crop_file = tmp_path / "photo_crop_0.jpg"
    Image.new("RGB", (200, 100), color=(30, 60, 90)).save(orig, format="JPEG")
    Image.new("RGB", (180, 40), color=(30, 60, 90)).save(crop_file, format="JPEG")

    res = ProcessingResult(
        session_id=sess.id,
        original_path=str(orig),
        original_filename="photo.jpg",
        status="pending",
    )
    session.add(res)
    session.commit()
    session.refresh(res)

    # Wide bbox: 180x40 -> AR = 4.5 (> 3.0 difficulty warning)
    monkeypatch.setattr(
        detection,
        "detect_and_crop",
        lambda _p, _d: [{
            "crop_path": str(crop_file),
            "crop_index": 0,
            "confidence": 0.82,
            "class_name": "dolphin",
            "bbox": (10, 20, 180, 40),
        }],
    )
    monkeypatch.setattr(
        identification,
        "extract_embedding",
        lambda _p: torch.tensor([1.0, 0.0, 0.0, 0.0], dtype=torch.float32),
    )
    monkeypatch.setattr(
        gallery_service,
        "find_matches",
        lambda _e, top_k=5: [{"id": "#5", "score": 0.42}],
    )

    # Case 1: rejection_threshold=None (default until T-15.2) -> is_low_confidence stays None
    monkeypatch.setattr(settings, "rejection_threshold", None)
    pipeline._process_single_image(res, tmp_path, session)
    session.commit()
    crops = session.exec(select(Crop).where(Crop.result_id == res.id)).all()
    assert len(crops) == 1
    assert crops[0].aspect_ratio == 4.5
    assert crops[0].is_low_confidence is None

    # Case 2: rejection_threshold=0.60 -> 0.42 < 0.60 triggers is_low_confidence=True
    res2 = ProcessingResult(
        session_id=sess.id,
        original_path=str(orig),
        original_filename="photo2.jpg",
        status="pending",
    )
    session.add(res2)
    session.commit()
    session.refresh(res2)
    monkeypatch.setattr(settings, "rejection_threshold", 0.60)
    pipeline._process_single_image(res2, tmp_path, session)
    session.commit()
    crops2 = session.exec(select(Crop).where(Crop.result_id == res2.id)).all()
    assert crops2[0].is_low_confidence is True
