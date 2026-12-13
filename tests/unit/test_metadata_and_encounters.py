"""Unit tests for EXIF/GPS extraction, image_id hash, side parsing, encounters, and SQLite migrations."""
from datetime import datetime
from pathlib import Path

from PIL import Image
from sqlalchemy import text
from sqlmodel import create_engine

from app.database import apply_additive_migrations
from app.services.metadata import (
    EncounterInput,
    assign_encounters,
    compute_image_id,
    extract_image_metadata,
    haversine_meters,
    parse_side_from_filename,
)


def test_parse_side_from_filename_patterns():
    assert parse_side_from_filename("LGN0060_R_20201120.JPG") == "R"
    assert parse_side_from_filename("LGN0012_l_20210504.jpg") == "L"
    assert parse_side_from_filename("boto-R.jpg") == "R"
    assert parse_side_from_filename("2Y8A4463.JPG") is None


def test_extract_image_metadata_reads_exif_datetime_and_gps(tmp_path: Path):
    img_path = tmp_path / "LGN0060_R_20250410.jpg"
    img = Image.new("RGB", (120, 80), color=(30, 80, 120))
    exif = img.getexif()
    exif[306] = "2025:04:10 14:25:30"
    # GPS IFD (0x8825): Laguna approx (-28.483333, -48.783333)
    gps_ifd = exif.get_ifd(0x8825)
    gps_ifd[1] = "S"
    gps_ifd[2] = (28.0, 29.0, 0.0)
    gps_ifd[3] = "W"
    gps_ifd[4] = (48.0, 47.0, 0.0)
    img.save(img_path, format="JPEG", exif=exif.tobytes())

    meta = extract_image_metadata(img_path)
    assert meta["image_id"] == compute_image_id(img_path)
    assert len(meta["image_id"]) == 16
    assert meta["side"] == "R"
    assert meta["width"] == 120
    assert meta["height"] == 80
    assert meta["capture_date"] == datetime(2025, 4, 10, 14, 25, 30)
    assert meta["gps_lat"] == -28.483333
    assert meta["gps_lon"] == -48.783333


def test_assign_encounters_respects_day_time_and_gps_rules():
    items = [
        EncounterInput(1, "a.jpg", datetime(2025, 4, 10, 10, 0, 0), -28.4800, -48.7800),
        # 5 min later, ~50m away -> SAME encounter
        EncounterInput(2, "b.jpg", datetime(2025, 4, 10, 10, 5, 0), -28.4804, -48.7800),
        # 6 min later, ~2km away -> NEW encounter (distance > 500m)
        EncounterInput(3, "c.jpg", datetime(2025, 4, 10, 10, 11, 0), -28.5000, -48.7800),
        # 25 min later, same spot -> NEW encounter (gap > 15m)
        EncounterInput(4, "d.jpg", datetime(2025, 4, 10, 10, 36, 0), -28.5000, -48.7800),
        # Next calendar day, 5 min after midnight -> NEW encounter (never crosses days)
        EncounterInput(5, "e.jpg", datetime(2025, 4, 10, 23, 58, 0), None, None),
        EncounterInput(6, "f.jpg", datetime(2025, 4, 11, 0, 2, 0), None, None),
        # Missing EXIF -> low confidence fallback
        EncounterInput(7, "g.jpg", None, None, None),
    ]
    assigned = assign_encounters(items, session_prefix="S1")
    assert assigned[1][0] == assigned[2][0]
    assert assigned[3][0] != assigned[2][0]
    assert assigned[4][0] != assigned[3][0]
    assert assigned[5][0] != assigned[6][0]
    assert assigned[7][1] == "low"
    assert haversine_meters(-28.48, -48.78, -28.48, -48.78) == 0.0


def test_apply_additive_migrations_upgrades_legacy_sqlite_schema(tmp_path: Path):
    db_path = tmp_path / "legacy.db"
    engine = create_engine(f"sqlite:///{db_path}")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE results (id INTEGER PRIMARY KEY, original_filename VARCHAR)"))
        conn.execute(text("CREATE TABLE crops (id INTEGER PRIMARY KEY, crop_path VARCHAR)"))
        conn.execute(text("CREATE TABLE catalog_images (id INTEGER PRIMARY KEY, original_image_path VARCHAR)"))
        conn.execute(text("CREATE TABLE catalog_crops (id INTEGER PRIMARY KEY, crop_path VARCHAR)"))

    apply_additive_migrations(engine)
    # Must be idempotent if called twice
    apply_additive_migrations(engine)

    with engine.connect() as conn:
        res_cols = {r[1] for r in conn.execute(text("PRAGMA table_info(results)")).fetchall()}
        crop_cols = {r[1] for r in conn.execute(text("PRAGMA table_info(crops)")).fetchall()}
        ci_cols = {r[1] for r in conn.execute(text("PRAGMA table_info(catalog_images)")).fetchall()}
        cc_cols = {r[1] for r in conn.execute(text("PRAGMA table_info(catalog_crops)")).fetchall()}

    assert {"image_id", "side", "encounter_id", "encounter_confidence"}.issubset(res_cols)
    assert {"rank_of_confirmed", "review_duration_ms", "aspect_ratio", "is_low_confidence"}.issubset(crop_cols)
    assert {"image_id", "capture_date", "gps_lat", "gps_lon", "side", "encounter_id"}.issubset(ci_cols)
    assert {"extractor_name", "embedding_dim"}.issubset(cc_cols)
