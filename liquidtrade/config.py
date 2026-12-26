"""Application configuration loaded from environment variables."""

from dataclasses import dataclass
import logging
import os
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    database_path: Path
    upload_dir: Path
    max_upload_size_bytes: int
    log_level: str
    ocr_engine: str
    tesseract_cmd: str | None


def get_settings() -> Settings:
    load_dotenv(PROJECT_ROOT / ".env")
    try:
        max_upload_mb = int(os.getenv("MAX_UPLOAD_SIZE_MB", "20"))
    except ValueError as exc:
        raise ValueError("MAX_UPLOAD_SIZE_MB must be a positive integer") from exc
    if max_upload_mb < 1:
        raise ValueError("MAX_UPLOAD_SIZE_MB must be a positive integer")

    database_path = Path(os.getenv("DATABASE_PATH", "data/liquidtrade.db"))
    upload_dir = Path(os.getenv("UPLOAD_DIR", "data/uploads"))
    if not database_path.is_absolute():
        database_path = PROJECT_ROOT / database_path
    if not upload_dir.is_absolute():
        upload_dir = PROJECT_ROOT / upload_dir

    return Settings(
        database_path=database_path,
        upload_dir=upload_dir,
        max_upload_size_bytes=max_upload_mb * 1024 * 1024,
        log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
        ocr_engine=os.getenv("OCR_ENGINE", "disabled"),
        tesseract_cmd=os.getenv("TESSERACT_CMD") or None,
    )


def configure_logging(level: str) -> None:
    numeric_level = getattr(logging, level.upper(), None)
    if not isinstance(numeric_level, int):
        raise ValueError(f"Invalid LOG_LEVEL: {level}")
    logging.basicConfig(
        level=numeric_level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
