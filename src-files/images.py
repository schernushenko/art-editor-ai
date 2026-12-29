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
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
    ".mp4": "video/mp4",
}


def file_to_data_uri(path: str | Path, mime_type: str | None = None) -> str:
    """Прочитать файл и преобразовать его в data-URI с MIME по расширению."""
    image_path = Path(path)
    mime_type = SUPPORTED_MIME_TYPES.get(
        image_path.suffix.lower(),
        mimetypes.guess_type(image_path.name)[0],
    ) if mime_type is None else mime_type
    if not mime_type or not mime_type.startswith(("image/", "audio/", "video/")):
        raise ValueError(f"Не удалось определить MIME-тип файла: {image_path.name}")
    encoded = base64.b64encode(image_path.read_bytes()).decode("ascii")
    return f"data:{mime_type};base64,{encoded}"


def audio_to_data_uri(path: str | Path) -> str:
    """Прочитать аудиофайл и преобразовать его в data-URI."""
    audio_path = Path(path)
    mime_type = SUPPORTED_MIME_TYPES.get(audio_path.suffix.lower())
    if mime_type not in {"audio/mpeg", "audio/wav", "audio/ogg"}:
        raise ValueError(f"Неподдерживаемый формат аудио: {audio_path.name}")
    return file_to_data_uri(audio_path, mime_type)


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
