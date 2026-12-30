"""Хранение настроек и локальных файлов приложения."""

import base64
import json
import os
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Protocol

from PySide6.QtCore import QSettings, QStandardPaths, QUrl
from PySide6.QtGui import QImage


class LegacyHistoryImporter(Protocol):
    """Минимальный интерфейс для однократного импорта истории."""

    def import_legacy_history(self, entries: list[dict[str, Any]]) -> None:
        """Перенести записи JSON в постоянное хранилище."""


class AppStorage:
    """Работа с пользовательскими настройками и локальными результатами."""

    def __init__(self) -> None:
        self.settings = QSettings("KodikImageStudio", "Kodik Image Studio")
        data_dir = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.AppDataLocation
        )
        self.app_dir = Path(data_dir) if data_dir else Path.home() / ".kodik-image-studio"
        self.output_dir = self.app_dir / "output"
        self.references_dir = self.app_dir / "references"
        self.history_db_path = self.app_dir / "history.db"
        self.history_path = self.app_dir / "history.json"
        self.catalog_cache_path = self.app_dir / "catalog_cache.json"
        self.api_log_path = self.app_dir / "api_requests.log"
        self._api_log_lock = threading.Lock()
        self._history_db_existed = self.history_db_path.exists()
        self.app_dir.mkdir(parents=True, exist_ok=True)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.references_dir.mkdir(parents=True, exist_ok=True)

    def append_api_log(self, message: str) -> None:
        """Потокобезопасно добавить запись журнала запросов к ИИ-сервису."""
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        line = f"[{timestamp}] {message}"
        with self._api_log_lock:
            try:
                with self.api_log_path.open("a", encoding="utf-8") as log_file:
                    log_file.write(line + "\n")
            except OSError:
                pass

    def load_catalog_cache(self, ttl_hours: int = 24) -> dict | None:
        """Загрузить свежий кэш каталога моделей с проверкой TTL."""
        try:
            raw = json.loads(self.catalog_cache_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return None
            fetched_at = datetime.fromisoformat(str(raw.get("fetched_at", "")))
            age_seconds = (datetime.now() - fetched_at).total_seconds()
            if age_seconds < 0 or age_seconds > ttl_hours * 3600:
                return None
            surfaces = raw.get("surfaces")
            return raw if isinstance(surfaces, dict) else None
        except (OSError, ValueError, json.JSONDecodeError):
            return None

    def save_catalog_cache(self, data: dict) -> None:
        """Атомарно сохранить кэш каталога и отметку времени."""
        payload = dict(data)
        payload["fetched_at"] = datetime.now().isoformat(timespec="seconds")
        temporary = self.catalog_cache_path.with_suffix(".json.tmp")
        try:
            temporary.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            os.replace(temporary, self.catalog_cache_path)
        except OSError:
            temporary.unlink(missing_ok=True)
            raise

    def migrate_history(
        self, importer: LegacyHistoryImporter, logger: Callable[[str], None]
    ) -> None:
        """Однократно импортировать старый JSON, если SQLite ещё не существовала."""
        if self._history_db_existed or not self.history_path.is_file():
            return
        try:
            raw: Any = json.loads(self.history_path.read_text(encoding="utf-8"))
            entries = raw if isinstance(raw, list) else []
            importer.import_legacy_history(
                [entry for entry in entries if isinstance(entry, dict)]
            )
            backup = self.app_dir / "history.json.bak"
            self.history_path.replace(backup)
            logger(f"История перенесена из history.json ({len(entries)} записей).")
        except (OSError, ValueError) as exc:
            logger(f"Не удалось перенести history.json: {exc}")

    def get_setting(self, key: str, default: Any = "") -> Any:
        """Получить настройку с заданным значением по умолчанию."""
        return self.settings.value(key, default)

    def set_setting(self, key: str, value: Any) -> None:
        """Сохранить настройку."""
        self.settings.setValue(key, value)
        self.settings.sync()

    def get_media_url(self, path: Path) -> str:
        """Преобразовать абсолютный путь к локальному медиа в URL."""
        return QUrl.fromLocalFile(str(path.resolve())).toString()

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

    def save_video(self, video_bytes: bytes, index: int = 1) -> Path:
        """Сохранить MP4 в output/ под уникальным именем."""
        if not video_bytes:
            raise ValueError("Нельзя сохранить пустой видеофайл.")
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        destination = self.output_dir / f"{timestamp}_{index}.mp4"
        while destination.exists():
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            destination = self.output_dir / f"{timestamp}_{index}.mp4"
        try:
            destination.write_bytes(video_bytes)
        except OSError:
            destination.unlink(missing_ok=True)
            raise
        return destination
