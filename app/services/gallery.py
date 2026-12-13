"""
DolphinID — Gallery service.

Loads and manages the dolphin gallery (PKL file with embeddings + metadata).
This is the core reference data used for matching unknown dolphins.

Provides methods to:
  - Load gallery from PKL file
  - Find matches against the FAISS/cosine-similarity index
  - Import PKL entries into the catalog DB
  - Add new catalog entries from approved crops
  - Rebuild the FAISS index from the DB
"""
import json
import pickle
import logging
import shutil
import threading
import time
from pathlib import Path
from dataclasses import dataclass, field

import torch
import torch.nn.functional as F
import numpy as np

from sqlmodel import Session, select

from app.config import settings

logger = logging.getLogger(__name__)


@dataclass
class GalleryEntry:
    """A single entry in the dolphin gallery."""
    label: str           # e.g. "#5"
    embedding: np.ndarray  # 512-dim vector
    image_path: str      # Path to the source crop image


@dataclass
class GalleryData:
    """Loaded gallery with pre-computed tensors for fast matching."""
    entries: list[GalleryEntry] = field(default_factory=list)
    embeddings_tensor: torch.Tensor | None = None  # [N x 512] normalized
    labels: list[str] = field(default_factory=list)
    individuals: dict[str, list[int]] = field(default_factory=dict)  # label -> [indices]
    embedding_map_2d: np.ndarray | None = None  # [N x 2] UMAP projection (cached)

    @property
    def size(self) -> int:
        return len(self.entries)

    def get_individual_labels(self) -> list[str]:
        """Return sorted list of unique individual labels."""
        return sorted(self.individuals.keys())

    def get_individual_entries(self, label: str) -> list[GalleryEntry]:
        """Return all gallery entries for a given individual."""
        indices = self.individuals.get(label, [])
        return [self.entries[i] for i in indices]


class GalleryService:
    """Manages loading and querying the dolphin gallery."""

    def __init__(self):
        self._gallery: GalleryData | None = None
        self._umap_lock = threading.Lock()
        self._umap_computing: bool = False
        self._umap_error: str | None = None

    @property
    def is_loaded(self) -> bool:
        return self._gallery is not None

    @property
    def is_umap_ready(self) -> bool:
        return self._gallery is not None and self._gallery.embedding_map_2d is not None

    @property
    def is_umap_computing(self) -> bool:
        return self._umap_computing

    @property
    def umap_error(self) -> str | None:
        return self._umap_error

    @property
    def gallery(self) -> GalleryData:
        if self._gallery is None:
            raise RuntimeError("Gallery not loaded. Call load() first.")
        return self._gallery

    def load(self, pkl_path: Path | None = None) -> GalleryData:
        """Load gallery from PKL file."""
        path = pkl_path or settings.gallery_pkl
        if not path.exists():
            raise FileNotFoundError(f"Gallery file not found: {path}")

        logger.info(f"Loading gallery from {path}...")
        with open(path, "rb") as f:
            raw_gallery = pickle.load(f)

        entries: list[GalleryEntry] = []
        embeddings_list: list[torch.Tensor] = []
        labels: list[str] = []
        individuals: dict[str, list[int]] = {}

        for i, item in enumerate(raw_gallery):
            label = item["label"]
            embedding = np.array(item["embedding"], dtype=np.float32)
            # PKL uses 'path' key with relative paths (e.g. experiments/...)
            image_path = item.get("path", item.get("image_path", item.get("crop_path", "")))

            entries.append(GalleryEntry(label=label, embedding=embedding, image_path=image_path))
            emb_tensor = F.normalize(torch.tensor(embedding).float(), p=2, dim=0)
            embeddings_list.append(emb_tensor)
            labels.append(label)

            if label not in individuals:
                individuals[label] = []
            individuals[label].append(i)

        embeddings_tensor = torch.stack(embeddings_list) if embeddings_list else torch.empty(0, settings.embedding_size)

        self._gallery = GalleryData(
            entries=entries,
            embeddings_tensor=embeddings_tensor,
            labels=labels,
            individuals=individuals,
        )

        logger.info(f"Gallery loaded: {len(entries)} vectors, {len(individuals)} individuals")
        return self._gallery

    def resolve_image_path(self, relative_path: str) -> Path:
        """
        Resolve a gallery image path.

        PKL stores relative paths like 'experiments/train_.../dataset_crops/...'.
        These are resolved against gallery_base_path from settings.
        """
        p = Path(relative_path)
        if p.is_absolute() and p.exists():
            return p

        # Resolve against the configured base path
        resolved = settings.gallery_base_path / relative_path
        return resolved

    def compute_2d_projection(self) -> np.ndarray:
        """
        Compute a 2D UMAP projection of all gallery embeddings.

        The result is cached in GalleryData.embedding_map_2d so subsequent
        calls return instantly. Uses random_state=42 for deterministic output
        and a lock to prevent duplicate concurrent computations.
        """
        gallery = self.gallery

        # Fast path: return cached projection if already computed
        if gallery.embedding_map_2d is not None:
            return gallery.embedding_map_2d

        with self._umap_lock:
            gallery = self.gallery
            if gallery.embedding_map_2d is not None:
                return gallery.embedding_map_2d

            if gallery.size == 0:
                gallery.embedding_map_2d = np.empty((0, 2), dtype=np.float32)
                return gallery.embedding_map_2d

            self._umap_computing = True
            self._umap_error = None
            try:
                import umap

                logger.info(f"Computing UMAP 2D projection for {gallery.size} embeddings...")
                t0 = time.time()

                embeddings = gallery.embeddings_tensor.numpy()
                n_neighbors = min(15, gallery.size - 1) if gallery.size > 1 else 1

                reducer = umap.UMAP(
                    n_components=2,
                    n_neighbors=n_neighbors,
                    min_dist=0.3,
                    metric="cosine",
                    random_state=42,
                )
                coords = reducer.fit_transform(embeddings).astype(np.float32)

                gallery.embedding_map_2d = coords
                elapsed = time.time() - t0
                logger.info(f"UMAP projection computed in {elapsed:.1f}s")
                return coords
            except Exception as exc:
                self._umap_error = str(exc)
                logger.exception("Failed to compute UMAP 2D projection: %s", exc)
                raise
            finally:
                self._umap_computing = False

    def start_2d_projection_async(self) -> bool:
        """
        Launch 2D UMAP projection in a background daemon thread so server startup
        and index rebuilds return immediately without blocking HTTP requests.

        Returns True if a new background computation was started, False otherwise.
        """
        if not self.is_loaded or self._gallery is None or self._gallery.size == 0:
            return False
        if self._gallery.embedding_map_2d is not None or self._umap_computing:
            return False

        self._umap_computing = True
        self._umap_error = None

        def _worker():
            try:
                self.compute_2d_projection()
            except Exception:
                # Already logged and stored in self._umap_error
                pass

        thread = threading.Thread(target=_worker, name="dolphinid-umap", daemon=True)
        thread.start()
        return True

    def find_matches(self, query_embedding: torch.Tensor, top_k: int = 5) -> list[dict]:
        """
        Find the top-k most similar distinct individuals in the gallery.

        Aggregates by maximum cosine similarity per individual across the full
        indexed gallery (never truncating by crop count before deduplication),
        with deterministic tie-breaking by score descending then label ascending.
        """
        gallery = self.gallery
        if gallery.embeddings_tensor is None or gallery.size == 0 or top_k <= 0:
            return []

        # Ensure normalized
        query = F.normalize(query_embedding.unsqueeze(0).float(), p=2, dim=1)  # [1 x D]
        if query.shape[1] != gallery.embeddings_tensor.shape[1]:
            raise ValueError(
                f"Embedding dimension mismatch: query={query.shape[1]} vs "
                f"gallery={gallery.embeddings_tensor.shape[1]}"
            )

        # Cosine similarity against the entire gallery
        similarities = torch.mm(query, gallery.embeddings_tensor.t()).squeeze(0)  # [N]
        scores = similarities.tolist()

        # Max similarity per distinct individual across all gallery entries
        best_per_individual: dict[str, float] = {}
        for label, score in zip(gallery.labels, scores):
            prev = best_per_individual.get(label)
            if prev is None or score > prev:
                best_per_individual[label] = score

        ranked = sorted(
            best_per_individual.items(),
            key=lambda item: (-item[1], item[0]),
        )[:top_k]

        return [{"id": label, "score": round(float(score), 4)} for label, score in ranked]

    # ------------------------------------------------------------------
    # Catalog management methods
    # ------------------------------------------------------------------

    def import_from_pkl(self, db: Session) -> int:
        """
        Import all PKL gallery entries into the catalog DB.

        For each entry, creates:
          - Individual (if label doesn't already exist)
          - CatalogImage (PKL entries ARE crops, so this points to the crop path)
          - CatalogCrop (same crop path, with the stored embedding)

        Returns:
            Number of entries imported.
        """
        from app.models.individual import Individual
        from app.models.catalog import CatalogImage, CatalogCrop

        gallery = self.gallery  # Raises if not loaded

        imported = 0
        seen_labels: set[str] = set()

        for entry in gallery.entries:
            resolved_path = str(self.resolve_image_path(entry.image_path))

            # Create Individual if not already present
            if entry.label not in seen_labels:
                existing = db.exec(
                    select(Individual).where(Individual.label == entry.label)
                ).first()
                if existing is None:
                    db.add(Individual(label=entry.label))
                seen_labels.add(entry.label)

            # Create CatalogImage — PKL entries are crops, so both image and
            # crop point to the same file path
            catalog_image = CatalogImage(
                individual_label=entry.label,
                original_image_path=resolved_path,
            )
            db.add(catalog_image)
            db.flush()  # Need the id for CatalogCrop FK

            # Create CatalogCrop with the embedding and extractor provenance
            catalog_crop = CatalogCrop(
                catalog_image_id=catalog_image.id,
                crop_path=resolved_path,
                embedding_json=json.dumps(entry.embedding.tolist()),
                extractor_name="v5",
                embedding_dim=int(entry.embedding.shape[0]),
                bbox_x=None,
                bbox_y=None,
                bbox_w=None,
                bbox_h=None,
            )
            db.add(catalog_crop)
            imported += 1

        db.commit()
        logger.info(f"Imported {imported} PKL entries into catalog DB")
        return imported

    def add_to_catalog(
        self,
        crop: "Crop",
        result: "ProcessingResult",
        individual_label: str | None,
        db: Session,
    ) -> "CatalogImage":
        """
        Add an approved crop to the catalog.

        Copies files to the catalog directory structure, creates DB entries,
        and extracts a fresh embedding from the crop image.

        Args:
            crop: The approved Crop entry
            result: The parent ProcessingResult (for original image + session info)
            individual_label: Label to assign (e.g. "#5"), or None for unclassified
            db: Database session

        Returns:
            The newly created CatalogImage.
        """
        from app.models.individual import Individual
        from app.models.catalog import CatalogImage, CatalogCrop
        from app.services import identification

        subfolder = individual_label if individual_label else "unclassified"

        # Copy original image to catalog originals directory
        original_src = Path(result.original_path)
        originals_dest_dir = settings.catalog_originals_dir / subfolder
        originals_dest_dir.mkdir(parents=True, exist_ok=True)
        original_dest = originals_dest_dir / original_src.name
        # Avoid overwriting — add suffix if file exists
        original_dest = _unique_path(original_dest)
        shutil.copy2(str(original_src), str(original_dest))

        # Copy crop image to catalog crops directory
        crop_src = Path(crop.crop_path)
        crops_dest_dir = settings.catalog_crops_dir / subfolder
        crops_dest_dir.mkdir(parents=True, exist_ok=True)
        crop_dest = crops_dest_dir / crop_src.name
        crop_dest = _unique_path(crop_dest)
        shutil.copy2(str(crop_src), str(crop_dest))

        # Create Individual if needed
        if individual_label is not None:
            existing = db.exec(
                select(Individual).where(Individual.label == individual_label)
            ).first()
            if existing is None:
                db.add(Individual(label=individual_label))

        # Create CatalogImage (propagating EXIF/encounter metadata locally — I-10)
        catalog_image = CatalogImage(
            individual_label=individual_label,
            original_image_path=str(original_dest),
            image_id=result.image_id,
            capture_date=result.capture_date,
            gps_lat=result.gps_lat,
            gps_lon=result.gps_lon,
            side=result.side,
            encounter_id=result.encounter_id,
            source_session_id=result.session_id,
            source_result_id=result.id,
        )
        db.add(catalog_image)
        db.flush()

        # Extract fresh embedding from the crop using the active extractor
        embedding = identification.extract_embedding(str(crop_dest))
        embedding_json = json.dumps(embedding.tolist())
        active_ext = settings.extractor_name.strip().lower()

        # Create CatalogCrop
        catalog_crop = CatalogCrop(
            catalog_image_id=catalog_image.id,
            crop_path=str(crop_dest),
            bbox_x=crop.bbox_x,
            bbox_y=crop.bbox_y,
            bbox_w=crop.bbox_w,
            bbox_h=crop.bbox_h,
            embedding_json=embedding_json,
            extractor_name=active_ext,
            embedding_dim=int(embedding.numel()),
        )
        db.add(catalog_crop)
        db.commit()

        logger.info(
            f"Added crop {crop.id} to catalog as CatalogImage {catalog_image.id} "
            f"(label={individual_label or 'unclassified'})"
        )
        return catalog_image

    def rebuild_index_from_db(self, db: Session, extractor_name: str | None = None) -> dict:
        """
        Rebuild the in-memory gallery index from classified catalog entries in DB
        matching the active extractor (preventing mixed embedding spaces).

        Legacy rows with extractor_name IS NULL are treated as 'v5'.
        """
        from app.models.catalog import CatalogImage, CatalogCrop

        target_ext = (extractor_name or settings.extractor_name).strip().lower()

        statement = (
            select(CatalogCrop, CatalogImage)
            .join(CatalogImage, CatalogCrop.catalog_image_id == CatalogImage.id)
            .where(CatalogCrop.embedding_json.isnot(None))  # noqa: E711
            .where(CatalogImage.individual_label.isnot(None))  # noqa: E711
        )
        rows = db.exec(statement).all()

        entries: list[GalleryEntry] = []
        embeddings_list: list[torch.Tensor] = []
        labels: list[str] = []
        individuals: dict[str, list[int]] = {}
        skipped_incompatible = 0
        expected_dim: int | None = None

        for catalog_crop, catalog_image in rows:
            label = (catalog_image.individual_label or "").strip()
            if not label or label.lower() == "unclassified":
                continue

            crop_ext = (catalog_crop.extractor_name or "v5").strip().lower()
            if crop_ext != target_ext:
                skipped_incompatible += 1
                continue

            embedding = np.array(json.loads(catalog_crop.embedding_json), dtype=np.float32)
            if expected_dim is None:
                expected_dim = int(embedding.shape[0])
            elif int(embedding.shape[0]) != expected_dim:
                skipped_incompatible += 1
                continue

            idx = len(entries)
            entries.append(GalleryEntry(
                label=label,
                embedding=embedding,
                image_path=catalog_crop.crop_path,
            ))
            emb_tensor = F.normalize(torch.tensor(embedding).float(), p=2, dim=0)
            embeddings_list.append(emb_tensor)
            labels.append(label)

            if label not in individuals:
                individuals[label] = []
            individuals[label].append(idx)

        fallback_dim = settings.active_embedding_dim
        embeddings_tensor = (
            torch.stack(embeddings_list)
            if embeddings_list
            else torch.empty(0, fallback_dim)
        )

        self._gallery = GalleryData(
            entries=entries,
            embeddings_tensor=embeddings_tensor,
            labels=labels,
            individuals=individuals,
            embedding_map_2d=None,  # Reset cached projection
        )

        stats = {
            "total_entries": len(entries),
            "total_individuals": len(individuals),
            "extractor_name": target_ext,
            "skipped_incompatible": skipped_incompatible,
        }
        logger.info(
            "Gallery index rebuilt from DB (%s): %d entries, %d individuals, %d skipped",
            target_ext,
            stats["total_entries"],
            stats["total_individuals"],
            skipped_incompatible,
        )
        return stats

    def reextract_catalog_embeddings(self, db: Session) -> dict:
        """
        Re-extract embeddings for all catalog crops using the currently configured
        extractor, update DB provenance, and rebuild the in-memory index.
        """
        from app.models.catalog import CatalogCrop
        from app.services import identification

        active_ext = settings.extractor_name.strip().lower()
        crops = db.exec(select(CatalogCrop)).all()

        updated = 0
        failed = 0
        for cc in crops:
            crop_path = Path(cc.crop_path)
            if not crop_path.exists():
                failed += 1
                continue
            try:
                emb = identification.extract_embedding(crop_path)
                cc.embedding_json = json.dumps(emb.tolist())
                cc.extractor_name = active_ext
                cc.embedding_dim = int(emb.numel())
                db.add(cc)
                updated += 1
            except Exception as exc:
                logger.warning("Failed to re-extract embedding for CatalogCrop %s: %s", cc.id, exc)
                failed += 1

        db.commit()
        stats = self.rebuild_index_from_db(db, extractor_name=active_ext)
        return {
            "extractor_name": active_ext,
            "updated_crops": updated,
            "failed_crops": failed,
            "index_stats": stats,
        }

    def get_index_status(self, db: Session) -> dict:
        """
        Return current index status: indexed vs classified DB counts for active extractor.
        """
        from app.models.catalog import CatalogCrop, CatalogImage
        from sqlmodel import func

        active_ext = settings.extractor_name.strip().lower()
        indexed = self._gallery.size if self._gallery else 0

        classified_rows = db.exec(
            select(CatalogCrop.extractor_name)
            .join(CatalogImage, CatalogCrop.catalog_image_id == CatalogImage.id)
            .where(CatalogCrop.embedding_json.isnot(None))  # noqa: E711
            .where(CatalogImage.individual_label.isnot(None))  # noqa: E711
        ).all()

        compatible_in_db = 0
        incompatible_in_db = 0
        for ext_name in classified_rows:
            norm = (ext_name or "v5").strip().lower()
            if norm == active_ext:
                compatible_in_db += 1
            else:
                incompatible_in_db += 1

        unclassified_in_db = db.exec(
            select(func.count(CatalogImage.id))
            .where(CatalogImage.individual_label.is_(None))  # noqa: E711
        ).one()

        return {
            "extractor_name": active_ext,
            "indexed": indexed,
            "total_in_db": compatible_in_db,
            "incompatible_in_db": incompatible_in_db,
            "unclassified_in_db": unclassified_in_db,
            "needs_rebuild": indexed != compatible_in_db,
        }


def _unique_path(path: Path) -> Path:
    """Return a unique file path by appending _1, _2, etc. if the path exists."""
    if not path.exists():
        return path
    stem = path.stem
    suffix = path.suffix
    parent = path.parent
    counter = 1
    while True:
        candidate = parent / f"{stem}_{counter}{suffix}"
        if not candidate.exists():
            return candidate
        counter += 1


# Singleton instance
gallery_service = GalleryService()
