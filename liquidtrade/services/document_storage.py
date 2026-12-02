"""Safe storage for original uploaded documents."""

from pathlib import Path
from uuid import uuid4

from liquidtrade.models import DocumentRecord

SUPPORTED_TYPES: dict[str, tuple[str, bytes]] = {
    ".pdf": ("application/pdf", b"%PDF-"),
    ".png": ("image/png", b"\x89PNG\r\n\x1a\n"),
    ".jpg": ("image/jpeg", b"\xff\xd8\xff"),
    ".jpeg": ("image/jpeg", b"\xff\xd8\xff"),
    ".tif": ("image/tiff", b"II*\x00"),
    ".tiff": ("image/tiff", b"II*\x00"),
}
TIFF_BIG_ENDIAN_SIGNATURE = b"MM\x00*"


class DocumentStorage:
    def __init__(self, upload_dir: Path, max_size_bytes: int) -> None:
        self.upload_dir = upload_dir
        self.max_size_bytes = max_size_bytes

    def save(
        self, case_id: str, original_filename: str, content: bytes
    ) -> DocumentRecord:
        extension = Path(original_filename).suffix.lower()
        file_type = SUPPORTED_TYPES.get(extension)
        if file_type is None:
            raise ValueError(f"Unsupported file type: {extension or 'unknown'}")
        if not content:
            raise ValueError("The uploaded file is empty")
        if len(content) > self.max_size_bytes:
            limit_mb = self.max_size_bytes // (1024 * 1024)
            raise ValueError(f"File exceeds the {limit_mb} MB upload limit")
        content_type, signature = file_type
        if not content.startswith(signature) and not (
            content_type == "image/tiff"
            and content.startswith(TIFF_BIG_ENDIAN_SIGNATURE)
        ):
            raise ValueError("File content does not match its filename type")
        original_name = Path(original_filename).name
        if len(original_name) > 255:
            raise ValueError("Filename must be 255 characters or fewer")

        self.upload_dir.mkdir(parents=True, exist_ok=True)
        stored_filename = f"{uuid4().hex}{extension}"
        destination = self.upload_dir / stored_filename
        with destination.open("xb") as stored_file:
            stored_file.write(content)
        return DocumentRecord(
            case_id=case_id,
            original_filename=original_name,
            stored_filename=stored_filename,
            storage_path=str(destination.resolve()),
            content_type=content_type,
            size_bytes=len(content),
        )

    @staticmethod
    def remove(document: DocumentRecord) -> None:
        Path(document.storage_path).unlink(missing_ok=True)
