"""Хранение настроек, истории и файлов результатов."""

import base64
import json
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSettings, QStandardPaths
from PySide6.QtGui import QImage

from core.models import GenerationHistoryItem


class AppStorage:
    """Работа с пользовательскими настройками и локальными результатами."""

    def __init__(self) -> None:
        self.settings = QSettings("KodikImageStudio", "Kodik Image Studio")
        data_dir = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.AppDataLocation
        )
        self.app_dir = Path(data_dir) if data_dir else Path.home() / ".kodik-image-studio"
        self.output_dir = self.app_dir / "output"
        self.history_path = self.app_dir / "history.json"
        self.app_dir.mkdir(parents=True, exist_ok=True)
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def get_setting(self, key: str, default: Any = "") -> Any:
        """Получить настройку с заданным значением по умолчанию."""
        return self.settings.value(key, default)

    def set_setting(self, key: str, value: Any) -> None:
        """Сохранить настройку."""
        self.settings.setValue(key, value)
        self.settings.sync()

    def save_api_key(self, api_key: str, remember: bool) -> None:
        """Сохранить ключ с простой обратимой обфускацией либо удалить его."""
        if remember and api_key:
            # Base64 — только обфускация; это не шифрование и не защита секрета.
            encoded = base64.b64encode(api_key.encode("utf-8")).decode("ascii")
            self.settings.setValue("api_key_obfuscated", encoded)
        else:
            self.settings.remove("api_key_obfuscated")
        self.settings.setValue("remember_api_key", remember and bool(api_key))
        self.settings.sync()

    def load_api_key(self) -> str:
        """Загрузить сохранённый ключ, возвращая пустую строку при повреждении."""
        encoded = self.settings.value("api_key_obfuscated", "")
        if not isinstance(encoded, str) or not encoded:
            return ""
        try:
            return base64.b64decode(encoded, validate=True).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            return ""

    def save_image(self, image_data: bytes, index: int) -> Path:
        """Сохранить изображение генерации как PNG-файл в output/."""
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        file_index = index
        destination = self.output_dir / f"{timestamp}_{file_index}.png"
        while destination.exists():
            file_index += 1
            destination = self.output_dir / f"{timestamp}_{file_index}.png"
        image = QImage.fromData(image_data)
        if image.isNull():
            raise ValueError("Ответ API не содержит корректного изображения.")
        if not image.save(str(destination), "PNG"):
            raise OSError(f"Не удалось сохранить изображение: {destination}")
        return destination

    def load_history(self) -> list[GenerationHistoryItem]:
        """Загрузить не более 20 корректных записей истории."""
        if not self.history_path.exists():
            return []
        try:
            raw: Any = json.loads(self.history_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        if not isinstance(raw, list):
            return []

        items: list[GenerationHistoryItem] = []
        for value in raw[:20]:
            if not isinstance(value, dict):
                continue
            try:
                item = GenerationHistoryItem(**value)
            except (TypeError, ValueError):
                continue
            if isinstance(item.image_path, str) and Path(item.image_path).is_file():
                items.append(item)
        return items

    def add_history(self, item: GenerationHistoryItem) -> list[GenerationHistoryItem]:
        """Добавить запись в начало истории и записать последние 20 элементов."""
        items = [item, *self.load_history()][:20]
        self.history_path.write_text(
            json.dumps([asdict(entry) for entry in items], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return items
