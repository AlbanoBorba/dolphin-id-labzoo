"""
DolphinID — Detection service (YOLO-World wrapper).

Handles loading YOLO-World and detecting dorsal fins in images.
"""
import logging
from pathlib import Path

import cv2
import numpy as np

from app.config import settings

logger = logging.getLogger(__name__)

# Lazy-loaded singleton
_yolo_model = None


def _get_yolo_model():
    """Load YOLO-World model (lazy singleton)."""
    global _yolo_model
    if _yolo_model is None:
        from ultralytics import YOLOWorld
        weights_path = settings.yolo_weights
        if not weights_path.exists():
            raise FileNotFoundError(f"YOLO weights not found: {weights_path}")
        logger.info(f"Loading YOLO-World from {weights_path}...")
        _yolo_model = YOLOWorld(str(weights_path))
        _yolo_model.set_classes(settings.yolo_classes)
        logger.info("YOLO-World loaded successfully.")
    return _yolo_model


def unload_yolo() -> None:
    """Explicitly unload YOLO model to free VRAM."""
    global _yolo_model
    if _yolo_model is not None:
        del _yolo_model
        _yolo_model = None
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        logger.info("YOLO-World unloaded.")


def _read_image_unicode(image_path: Path) -> np.ndarray | None:
    """Read an image via numpy buffer so Windows Unicode paths never fail in OpenCV."""
    data = np.fromfile(str(image_path), dtype=np.uint8)
    if data.size == 0:
        return None
    return cv2.imdecode(data, cv2.IMREAD_COLOR)


def _write_image_unicode(output_path: Path, image: np.ndarray, jpeg_quality: int = 92) -> None:
    """Write a JPEG image via OpenCV imencode + Path.write_bytes for Unicode path safety."""
    ok, encoded = cv2.imencode(".jpg", image, [int(cv2.IMWRITE_JPEG_QUALITY), jpeg_quality])
    if not ok:
        raise ValueError(f"Could not encode crop image: {output_path}")
    output_path.write_bytes(encoded.tobytes())


def detect_and_crop(
    image_path: Path,
    output_dir: Path,
    confidence: float | None = None,
    padding: int | None = None,
) -> list[dict]:
    """
    Detect dorsal fins in an image and save crops.

    Args:
        image_path: Path to the input image
        output_dir: Directory to save crop images
        confidence: YOLO confidence threshold (default from settings)
        padding: Padding around bounding box in pixels (default from settings)

    Returns:
        List of detection results, each with:
          - crop_path: Path to saved crop
          - confidence: YOLO confidence score
          - bbox: (x, y, w, h)
    """
    conf = settings.yolo_confidence if confidence is None else confidence
    pad = settings.yolo_crop_padding if padding is None else padding

    original_img = _read_image_unicode(image_path)
    if original_img is None:
        raise ValueError(f"Could not read image: {image_path}")

    model = _get_yolo_model()
    results = model.predict(original_img, conf=conf, verbose=False)
    result = results[0]

    if len(result.boxes) == 0:
        return []

    h_img, w_img = original_img.shape[:2]
    detections = []

    # Sort by confidence, process all detections
    sorted_boxes = sorted(result.boxes, key=lambda x: x.conf[0], reverse=True)

    output_dir.mkdir(parents=True, exist_ok=True)

    for crop_idx, box in enumerate(sorted_boxes):
        x1, y1, x2, y2 = map(int, box.xyxy[0])
        conf_score = float(box.conf[0])
        class_id = int(box.cls[0])
        class_name = result.names.get(class_id, f"class_{class_id}")

        # Apply padding
        x1 = max(0, x1 - pad)
        y1 = max(0, y1 - pad)
        x2 = min(w_img, x2 + pad)
        y2 = min(h_img, y2 + pad)

        crop = original_img[y1:y2, x1:x2]
        if crop.size == 0:
            continue
        crop_name = f"{image_path.stem}_crop_{crop_idx}.jpg"
        crop_path = output_dir / crop_name
        _write_image_unicode(crop_path, crop)

        detections.append({
            "crop_path": str(crop_path),
            "crop_index": crop_idx,
            "confidence": conf_score,
            "class_name": class_name,
            "bbox": (x1, y1, x2 - x1, y2 - y1),
        })

    return detections
