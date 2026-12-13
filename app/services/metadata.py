"""
DolphinID — Image metadata extraction and encounter clustering service.

Aligned with project invariants I-3, I-6, I-7, I-10 and T-03:
  - Content-addressed image_id = sha256(bytes)[:16]
  - EXIF extraction (capture_date, GPS lat/lon, image dimensions)
  - Filename side parser (L / R) for patterns like LGN0060_R_20201120.JPG
  - Encounter grouping: never crosses calendar days; consecutive photos within
    max_gap_minutes (default 15.0) and max_distance_meters (default 500.0) when
    both have valid GPS coordinates.
"""
from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence

from PIL import Image

# Common filename patterns carrying dorsal fin side (L/R)
_SIDE_PATTERNS = [
    re.compile(r"(?:^|[_\-\s])(L|R)(?:[_\-\s]|\.)", re.IGNORECASE),
    re.compile(r"LGN\d+[_\-](L|R)(?:[_\-.]|$)", re.IGNORECASE),
]

_EXIF_DATE_FORMATS = (
    "%Y:%m:%d %H:%M:%S",
    "%Y-%m-%d %H:%M:%S",
    "%Y:%m:%d %H:%M:%S%z",
)


def compute_image_id(image_path: Path) -> str:
    """Compute canonical content-addressed image_id (first 16 hex chars of SHA-256)."""
    digest = hashlib.sha256()
    with open(image_path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()[:16]


def parse_side_from_filename(filename: str) -> str | None:
    """Extract dorsal fin side ('L' or 'R') from filename when explicitly encoded."""
    stem_with_ext = Path(filename).name
    for pattern in _SIDE_PATTERNS:
        match = pattern.search(stem_with_ext)
        if match:
            return match.group(1).upper()
    return None


def _rational_to_float(value: Any) -> float:
    if hasattr(value, "numerator") and hasattr(value, "denominator"):
        return float(value.numerator) / float(value.denominator) if value.denominator else 0.0
    if isinstance(value, (tuple, list)) and len(value) == 2:
        num, den = value
        return float(num) / float(den) if den else 0.0
    return float(value)


def _dms_to_decimal(dms: Any, ref: Any) -> float | None:
    if dms is None or ref is None:
        return None
    if not isinstance(dms, (tuple, list)) or len(dms) != 3:
        return None
    try:
        deg = _rational_to_float(dms[0])
        minutes = _rational_to_float(dms[1])
        seconds = _rational_to_float(dms[2])
        decimal = deg + (minutes / 60.0) + (seconds / 3600.0)
        ref_str = ref.decode("utf-8", errors="ignore") if isinstance(ref, bytes) else str(ref)
        ref_str = ref_str.strip().upper()
        if ref_str in ("S", "W"):
            decimal = -abs(decimal)
        elif ref_str in ("N", "E"):
            decimal = abs(decimal)
        else:
            return None
        if math.isnan(decimal) or math.isinf(decimal):
            return None
        return round(decimal, 6)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _parse_exif_datetime(raw: Any) -> datetime | None:
    if not raw:
        return None
    text = raw.decode("utf-8", errors="ignore") if isinstance(raw, bytes) else str(raw)
    text = text.strip().strip("\x00")
    for fmt in _EXIF_DATE_FORMATS:
        try:
            dt = datetime.strptime(text, fmt)
            return dt.replace(tzinfo=None)
        except ValueError:
            continue
    return None


def extract_image_metadata(image_path: Path) -> dict[str, Any]:
    """
    Extract content hash, EXIF capture date, GPS coordinates, dimensions, and fin side.

    Returns a dictionary with keys:
      image_id, capture_date, gps_lat, gps_lon, width, height, side
    """
    meta: dict[str, Any] = {
        "image_id": compute_image_id(image_path),
        "capture_date": None,
        "gps_lat": None,
        "gps_lon": None,
        "width": None,
        "height": None,
        "side": parse_side_from_filename(image_path.name),
    }

    try:
        with Image.open(image_path) as img:
            meta["width"], meta["height"] = img.size
            exif = img.getexif()
            if exif:
                # ExifIFD (0x8769) holds DateTimeOriginal (36867) and DateTimeDigitized (36868)
                exif_ifd = {}
                try:
                    exif_ifd = exif.get_ifd(0x8769) or {}
                except Exception:
                    exif_ifd = {}

                raw_dt = (
                    exif_ifd.get(36867)  # DateTimeOriginal
                    or exif_ifd.get(36868)  # DateTimeDigitized
                    or exif.get(306)  # DateTime
                )
                meta["capture_date"] = _parse_exif_datetime(raw_dt)

                # GPSInfo IFD (0x8825)
                gps_ifd = {}
                try:
                    gps_ifd = exif.get_ifd(0x8825) or {}
                except Exception:
                    gps_ifd = {}

                if gps_ifd:
                    lat = _dms_to_decimal(gps_ifd.get(2), gps_ifd.get(1))
                    lon = _dms_to_decimal(gps_ifd.get(4), gps_ifd.get(3))
                    if (
                        lat is not None
                        and lon is not None
                        and -90.0 <= lat <= 90.0
                        and -180.0 <= lon <= 180.0
                        and not (lat == 0.0 and lon == 0.0)
                    ):
                        meta["gps_lat"] = lat
                        meta["gps_lon"] = lon
    except Exception:
        # Leave EXIF fields as None if unreadable or missing EXIF headers
        pass

    return meta


def haversine_meters(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Compute great-circle distance in meters between two WGS84 points."""
    r = 6371000.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = (
        math.sin(dphi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2
    )
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))
    return r * c


@dataclass
class EncounterInput:
    key: Any
    filename: str
    capture_date: datetime | None
    gps_lat: float | None
    gps_lon: float | None


def assign_encounters(
    items: Sequence[EncounterInput],
    session_prefix: str = "S",
    max_gap_minutes: float = 15.0,
    max_distance_meters: float = 500.0,
) -> dict[Any, tuple[str, str]]:
    """
    Assign encounter_id and encounter_confidence ('high' | 'low') following T-03 rules:
      - Photos with capture_date are sorted chronologically and grouped when on the
        same calendar day, consecutive delta <= max_gap_minutes, and (when both have
        GPS) haversine distance <= max_distance_meters.
      - Photos without capture_date receive a deterministic low-confidence fallback
        encounter ID per session.
    """
    dated = [it for it in items if it.capture_date is not None]
    undated = [it for it in items if it.capture_date is None]

    assignments: dict[Any, tuple[str, str]] = {}

    if dated:
        dated_sorted = sorted(dated, key=lambda x: (x.capture_date, x.filename))
        day_counters: dict[str, int] = {}
        current_enc_id = ""
        prev: EncounterInput | None = None

        for item in dated_sorted:
            assert item.capture_date is not None
            day_str = item.capture_date.strftime("%Y%m%d")

            start_new = False
            if prev is None or prev.capture_date is None:
                start_new = True
            else:
                prev_day = prev.capture_date.strftime("%Y%m%d")
                gap_minutes = (item.capture_date - prev.capture_date).total_seconds() / 60.0
                if day_str != prev_day or gap_minutes > max_gap_minutes:
                    start_new = True
                elif (
                    prev.gps_lat is not None
                    and prev.gps_lon is not None
                    and item.gps_lat is not None
                    and item.gps_lon is not None
                ):
                    dist = haversine_meters(prev.gps_lat, prev.gps_lon, item.gps_lat, item.gps_lon)
                    if dist > max_distance_meters:
                        start_new = True

            if start_new:
                day_counters[day_str] = day_counters.get(day_str, 0) + 1
                current_enc_id = f"ENC_{session_prefix}_{day_str}_{day_counters[day_str]:03d}"

            assignments[item.key] = (current_enc_id, "high")
            prev = item

    for item in undated:
        assignments[item.key] = (f"ENC_{session_prefix}_NOEXIF_001", "low")

    return assignments
