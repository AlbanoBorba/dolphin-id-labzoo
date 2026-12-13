"""Tests for non-blocking async UMAP startup and UX improvements."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import numpy as np
import torch

from app.services.gallery import GalleryData, GalleryEntry, GalleryService, gallery_service


def _make_dummy_gallery(n: int = 4) -> GalleryData:
    entries = []
    embs = []
    labels = []
    individuals: dict[str, list[int]] = {}
    for i in range(n):
        label = f"#{i % 2 + 1}"
        vec = np.zeros(8, dtype=np.float32)
        vec[i % 8] = 1.0
        entries.append(GalleryEntry(label=label, embedding=vec, image_path=f"crop_{i}.jpg"))
        embs.append(torch.tensor(vec))
        labels.append(label)
        individuals.setdefault(label, []).append(i)
    return GalleryData(
        entries=entries,
        embeddings_tensor=torch.stack(embs),
        labels=labels,
        individuals=individuals,
        embedding_map_2d=None,
    )


def test_start_2d_projection_async_is_non_blocking_and_deduplicated(monkeypatch):
    svc = GalleryService()
    svc._gallery = _make_dummy_gallery(4)

    started_evt = threading.Event()
    release_evt = threading.Event()
    call_count = 0

    def fake_compute() -> np.ndarray:
        nonlocal call_count
        call_count += 1
        started_evt.set()
        release_evt.wait(timeout=2.0)
        coords = np.zeros((4, 2), dtype=np.float32)
        svc._gallery.embedding_map_2d = coords
        svc._umap_computing = False
        return coords

    monkeypatch.setattr(svc, "compute_2d_projection", fake_compute)

    assert svc.start_2d_projection_async() is True
    assert started_evt.wait(timeout=2.0)
    assert svc.is_umap_computing is True
    assert svc.is_umap_ready is False
    # Calling again while computing must not spawn a duplicate thread
    assert svc.start_2d_projection_async() is False

    release_evt.set()
    deadline = time.time() + 2.0
    while svc.is_umap_computing and time.time() < deadline:
        time.sleep(0.01)

    assert call_count == 1
    assert svc.is_umap_ready is True
    assert svc.start_2d_projection_async() is False


def test_embedding_map_returns_computing_then_ready(client, monkeypatch):
    dummy = _make_dummy_gallery(4)
    monkeypatch.setattr(gallery_service, "_gallery", dummy)
    monkeypatch.setattr(gallery_service, "_umap_computing", True)

    resp_computing = client.get("/api/gallery/embedding-map")
    assert resp_computing.status_code == 200
    body = resp_computing.json()
    assert body["status"] == "computing"
    assert body["points"] == []

    # Simulate background completion
    dummy.embedding_map_2d = np.array(
        [[0.0, 1.0], [1.0, 0.0], [0.5, 0.5], [-0.5, -0.5]],
        dtype=np.float32,
    )
    monkeypatch.setattr(gallery_service, "_umap_computing", False)

    resp_ready = client.get("/api/gallery/embedding-map")
    assert resp_ready.status_code == 200
    ready_body = resp_ready.json()
    assert ready_body["status"] == "ready"
    assert ready_body["total_points"] == 4
    assert len(ready_body["points"]) == 4


def test_health_and_config_expose_umap_flags(client, monkeypatch):
    dummy = _make_dummy_gallery(2)
    dummy.embedding_map_2d = np.zeros((2, 2), dtype=np.float32)
    monkeypatch.setattr(gallery_service, "_gallery", dummy)
    monkeypatch.setattr(gallery_service, "_umap_computing", False)

    health = client.get("/health").json()
    assert health["umap_ready"] is True
    assert health["umap_computing"] is False

    cfg = client.get("/api/config").json()
    assert cfg["umap_ready"] is True
    assert cfg["umap_computing"] is False


def test_frontend_ux_hooks_present():
    root = Path(__file__).resolve().parents[1] / "app" / "static"
    app_js = (root / "js" / "app.js").read_text(encoding="utf-8")
    gallery_js = (root / "js" / "gallery.js").read_text(encoding="utf-8")

    assert "window.scrollTo" in app_js
    assert "aria-current" in app_js
    assert "gallery-search-input" in gallery_js
    assert "data.status === 'computing'" in gallery_js
