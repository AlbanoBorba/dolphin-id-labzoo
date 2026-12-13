"""
DolphinID — Database setup (SQLite + SQLModel) with safe additive schema migrations.
"""
import logging

from sqlalchemy import text
from sqlmodel import SQLModel, Session, create_engine

from app.config import settings

logger = logging.getLogger(__name__)

_engine = None

# Additive columns added across DolphinID schema revisions (safe on existing SQLite DBs)
_ADDITIVE_MIGRATIONS: dict[str, list[tuple[str, str]]] = {
    "results": [
        ("image_id", "VARCHAR"),
        ("side", "VARCHAR"),
        ("encounter_id", "VARCHAR"),
        ("encounter_confidence", "VARCHAR"),
    ],
    "crops": [
        ("rank_of_confirmed", "INTEGER"),
        ("review_duration_ms", "INTEGER"),
        ("aspect_ratio", "REAL"),
        ("is_low_confidence", "BOOLEAN"),
    ],
    "catalog_images": [
        ("image_id", "VARCHAR"),
        ("capture_date", "DATETIME"),
        ("gps_lat", "REAL"),
        ("gps_lon", "REAL"),
        ("side", "VARCHAR"),
        ("encounter_id", "VARCHAR"),
    ],
    "catalog_crops": [
        ("extractor_name", "VARCHAR"),
        ("embedding_dim", "INTEGER"),
    ],
}


def get_engine():
    """Get or create the SQLAlchemy engine (singleton)."""
    global _engine
    if _engine is None:
        settings.ensure_directories()
        url = settings.resolve_database_url()
        _engine = create_engine(url, echo=False, connect_args={"check_same_thread": False})
    return _engine


def apply_additive_migrations(engine) -> None:
    """Safely add newly introduced nullable columns to existing SQLite tables."""
    with engine.begin() as conn:
        for table_name, columns in _ADDITIVE_MIGRATIONS.items():
            existing_rows = conn.execute(text(f"PRAGMA table_info({table_name})")).fetchall()
            if not existing_rows:
                continue
            existing_cols = {row[1] for row in existing_rows}
            for col_name, col_type in columns:
                if col_name not in existing_cols:
                    logger.info("Applying schema migration: %s.%s (%s)", table_name, col_name, col_type)
                    conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_type}"))


def init_db() -> None:
    """Create all tables if they don't exist and apply safe additive migrations."""
    # Import models so SQLModel registers them
    import app.models  # noqa: F401
    engine = get_engine()
    SQLModel.metadata.create_all(engine)
    apply_additive_migrations(engine)


def get_session():
    """Yield a database session (for FastAPI dependency injection)."""
    engine = get_engine()
    with Session(engine) as session:
        yield session
