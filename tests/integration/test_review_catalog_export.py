"""Integration tests covering session filtering, crop review, catalog dedup, rebuild, and exports."""
import csv
import io
import json
from pathlib import Path

import numpy as np
import torch
from fastapi.testclient import TestClient
from PIL import Image
from sqlmodel import Session, select

from app.config import settings
from app.models.catalog import CatalogCrop, CatalogImage
from app.models.individual import Individual
from app.models.result import Crop, ProcessingResult
from app.models.session import ProcessingSession
from app.services import identification
from app.services.gallery import gallery_service


def _make_dummy_jpeg(path: Path, color: tuple[int, int, int] = (40, 120, 180)) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (64, 64), color=color).save(path, format="JPEG")
    return path


def _seed_session_with_crops(db: Session, tmp_path: Path) -> tuple[ProcessingSession, ProcessingResult, Crop, Crop, ProcessingResult]:
    sess = ProcessingSession(
        name="Embarque Teste",
        year=2026,
        source_dir=str(tmp_path),
        status="completed",
        total_images=2,
        processed_images=2,
    )
    db.add(sess)
    db.commit()
    db.refresh(sess)

    orig1 = _make_dummy_jpeg(tmp_path / "IMG_001.jpg")
    crop1_path = _make_dummy_jpeg(tmp_path / "crops" / "IMG_001_crop_0.jpg", color=(10, 20, 30))
    crop2_path = _make_dummy_jpeg(tmp_path / "crops" / "IMG_001_crop_1.jpg", color=(90, 80, 70))
    orig2 = _make_dummy_jpeg(tmp_path / "IMG_002.jpg", color=(200, 200, 200))

    res1 = ProcessingResult(
        session_id=sess.id,
        original_path=str(orig1),
        original_filename="IMG_001.jpg",
        status="needs_review",
        crop_count=2,
    )
    res2 = ProcessingResult(
        session_id=sess.id,
        original_path=str(orig2),
        original_filename="IMG_002.jpg",
        status="no_detection",
        crop_count=0,
    )
    db.add(res1)
    db.add(res2)
    db.commit()
    db.refresh(res1)
    db.refresh(res2)

    c1 = Crop(
        result_id=res1.id,
        crop_index=0,
        crop_path=str(crop1_path),
        yolo_confidence=0.91,
        yolo_class="dorsal fin",
        bbox_x=10,
        bbox_y=12,
        bbox_w=40,
        bbox_h=30,
        predicted_id="#5",
        match_confidence=0.87,
        top5_matches=json.dumps([{"id": "#5", "score": 0.87}, {"id": "#12", "score": 0.62}]),
        status="pending",
    )
    c2 = Crop(
        result_id=res1.id,
        crop_index=1,
        crop_path=str(crop2_path),
        yolo_confidence=0.45,
        yolo_class="dolphin",
        bbox_x=15,
        bbox_y=18,
        bbox_w=35,
        bbox_h=25,
        predicted_id="#12",
        match_confidence=0.38,
        top5_matches=json.dumps([{"id": "#12", "score": 0.38}, {"id": "#5", "score": 0.31}]),
        status="pending",
    )
    db.add(c1)
    db.add(c2)
    db.commit()
    db.refresh(c1)
    db.refresh(c2)
    return sess, res1, c1, c2, res2


def test_min_confidence_filter_and_exports_work_on_v3_schema(client: TestClient, session: Session, tmp_path: Path):
    sess, _, c1, c2, _ = _seed_session_with_crops(session, tmp_path)

    # Filter with min_confidence=0.50 keeps only c1 (0.87) and drops c2 (0.38) and res2 (no crops)
    resp = client.get(f"/api/sessions/{sess.id}/results", params={"min_confidence": 0.50})
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["total"] == 1
    assert len(payload["results"][0]["crops"]) == 1
    assert payload["results"][0]["crops"][0]["id"] == c1.id

    # CSV export must succeed (HTTP 200) with 3 rows (2 crops + 1 no_detection)
    csv_resp = client.get(f"/api/export/{sess.id}/csv")
    assert csv_resp.status_code == 200
    assert "text/csv" in csv_resp.headers["content-type"]
    rows = list(csv.DictReader(io.StringIO(csv_resp.text)))
    assert len(rows) == 3
    assert rows[0]["filename"] == "IMG_001.jpg"
    assert rows[0]["predicted_id"] == "#5"
    assert rows[2]["filename"] == "IMG_002.jpg"
    assert rows[2]["result_status"] == "no_detection"

    # HTML report export must succeed (HTTP 200) and show v3 statuses
    html_resp = client.get(f"/api/export/{sess.id}/report")
    assert html_resp.status_code == 200
    assert "Embarque Teste" in html_resp.text
    assert "IMG_001.jpg" in html_resp.text
    assert "#5 (87%)" in html_resp.text


def test_review_approve_then_classify_does_not_duplicate_catalog_and_rebuilds_cleanly(
    client: TestClient, session: Session, tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "data_dir", tmp_path / "app_data")
    settings.ensure_directories()
    monkeypatch.setattr(
        identification,
        "extract_embedding",
        lambda _p: torch.tensor([1.0, 0.0, 0.0, 0.0], dtype=torch.float32),
    )
    gallery_service._gallery = None

    sess, _, c1, c2, _ = _seed_session_with_crops(session, tmp_path)

    # Approve c1 without label -> creates 1 unclassified CatalogImage
    r1 = client.post(f"/api/results/crop/{c1.id}/approve")
    assert r1.status_code == 200
    assert r1.json()["new_status"] == "approved"

    # Idempotent repeat approve must NOT duplicate
    r1_dup = client.post(f"/api/results/crop/{c1.id}/approve")
    assert r1_dup.status_code == 200
    assert len(session.exec(select(CatalogImage)).all()) == 1

    # Unclassified crop must NOT enter matching index on rebuild
    reb0 = client.post("/api/gallery/rebuild-index")
    assert reb0.status_code == 200
    assert reb0.json()["stats"]["total_entries"] == 0
    assert reb0.json()["stats"]["total_individuals"] == 0

    # Now classify c1 as #5 -> updates existing CatalogImage in place (still 1 CatalogImage!)
    r2 = client.post(
        f"/api/results/crop/{c1.id}/classify",
        json={"individual_label": "#5", "notes": "Entalhe confirmado"},
    )
    assert r2.status_code == 200
    assert len(session.exec(select(CatalogImage)).all()) == 1
    assert len(session.exec(select(CatalogCrop)).all()) == 1

    # Reject c2 -> parent result becomes 'cataloged'
    r3 = client.post(f"/api/results/crop/{c2.id}/reject")
    assert r3.status_code == 200

    # Rebuild index -> now #5 is indexed once
    reb1 = client.post("/api/gallery/rebuild-index")
    assert reb1.status_code == 200
    assert reb1.json()["stats"]["total_entries"] == 1
    assert reb1.json()["stats"]["total_individuals"] == 1

    # Gallery listing must NOT double-count and must include total_images
    gal = client.get("/api/gallery/individuals")
    assert gal.status_code == 200
    gdata = gal.json()
    assert gdata["total_individuals"] == 1
    assert gdata["total_images"] == 1
    assert gdata["unclassified_count"] == 0
    assert gdata["individuals"][0]["total_images"] == 1

    # Detail endpoint must also report total_images == 1 (no PKL + DB doubling)
    det = client.get("/api/gallery/individuals/%235")
    assert det.status_code == 200
    assert det.json()["total_images"] == 1

    # Classifying a catalog image to a brand-new label creates Individual
    cat_img = session.exec(select(CatalogImage)).first()
    reclass = client.post(
        f"/api/gallery/catalog/images/{cat_img.id}/classify",
        json={"individual_label": "#99"},
    )
    assert reclass.status_code == 200
    assert session.exec(select(Individual).where(Individual.label == "#99")).first() is not None


def test_t23_telemetry_and_local_gps_propagation(
    client: TestClient, session: Session, tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "data_dir", tmp_path / "app_data_gps")
    settings.ensure_directories()
    monkeypatch.setattr(
        identification,
        "extract_embedding",
        lambda _p: torch.tensor([0.0, 1.0, 0.0, 0.0], dtype=torch.float32),
    )
    gallery_service._gallery = None

    sess, res1, c1, c2, _ = _seed_session_with_crops(session, tmp_path)
    res1.image_id = "0123456789abcdef"
    res1.side = "R"
    res1.encounter_id = "ENC_S1_20260410_001"
    res1.gps_lat = -28.4833
    res1.gps_lon = -48.7833
    session.add(res1)
    session.commit()

    # Classify c1 as #12 (rank 2 in top5_matches) with review_duration_ms=4200
    resp1 = client.post(
        f"/api/results/crop/{c1.id}/classify",
        json={"individual_label": "#12", "review_duration_ms": 4200},
    )
    assert resp1.status_code == 200
    assert resp1.json()["rank_of_confirmed"] == 2
    assert resp1.json()["review_duration_ms"] == 4200

    # Classify c2 as #77 (outside top5_matches -> rank None)
    resp2 = client.post(
        f"/api/results/crop/{c2.id}/classify",
        json={"individual_label": "#77", "review_duration_ms": 9100},
    )
    assert resp2.status_code == 200
    assert resp2.json()["rank_of_confirmed"] is None

    # CSV export includes telemetry & encounter_id, and does NOT leak raw GPS (I-10)
    csv_resp = client.get(f"/api/export/{sess.id}/csv")
    assert csv_resp.status_code == 200
    assert "-28.4833" not in csv_resp.text
    rows = list(csv.DictReader(io.StringIO(csv_resp.text)))
    assert rows[0]["encounter_id"] == "ENC_S1_20260410_001"
    assert rows[0]["side"] == "R"
    assert rows[0]["rank_of_confirmed"] == "2"
    assert rows[0]["review_duration_ms"] == "4200"
    assert rows[1]["rank_of_confirmed"] == ""

    # Individual detail exposes local gps_sightings for the offline Plotly map
    det = client.get("/api/gallery/individuals/%2312")
    assert det.status_code == 200
    sightings = det.json()["gps_sightings"]
    assert len(sightings) == 1
    assert sightings[0]["lat"] == -28.4833
    assert sightings[0]["lon"] == -48.7833
    assert sightings[0]["encounter_id"] == "ENC_S1_20260410_001"

