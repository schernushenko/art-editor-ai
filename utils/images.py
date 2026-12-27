"""Утилиты загрузки и отображения изображений."""

import base64
import mimetypes
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap


SUPPORTED_MIME_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}


def file_to_data_uri(path: str | Path) -> str:
    """Прочитать файл и преобразовать его в data-URI с MIME по расширению."""
    image_path = Path(path)
    mime_type = SUPPORTED_MIME_TYPES.get(
        image_path.suffix.lower(),
        mimetypes.guess_type(image_path.name)[0],
    )
    if not mime_type or not mime_type.startswith("image/"):
        raise ValueError(f"Не удалось определить MIME-тип файла: {image_path.name}")
    encoded = base64.b64encode(image_path.read_bytes()).decode("ascii")
    return f"data:{mime_type};base64,{encoded}"


def create_thumbnail(image_data: bytes, size: int = 96) -> QPixmap:
    """Создать миниатюру, сохраняя исходные пропорции."""
    pixmap = QPixmap()
    if not pixmap.loadFromData(image_data):
        raise ValueError("Файл не является изображением поддерживаемого формата.")
    return pixmap.scaled(
        size,
        size,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
