"""SQLite-репозиторий дерева генераций и файлов референсов."""

import mimetypes
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterator, Literal

from PySide6.QtGui import QImage

from core.storage import AppStorage


class HistoryRepository:
    """Хранит генерации в SQLite, а изображения — в каталогах приложения."""

    def __init__(
        self, storage: AppStorage, logger: Callable[[str], None] | None = None
    ) -> None:
        self.storage = storage
        self.db_path = storage.history_db_path
        self.logger = logger or (lambda _message: None)
        self._initialize_schema()
        storage.migrate_history(self, self.logger)

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        """Открыть соединение с включёнными внешними ключами и транзакцией."""
        connection: sqlite3.Connection | None = None
        try:
            connection = sqlite3.connect(self.db_path, timeout=10)
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA busy_timeout = 10000")
            with connection:
                yield connection
        except sqlite3.Error as exc:
            self.logger(f"Ошибка SQLite: {exc}")
            raise
        finally:
            if connection is not None:
                connection.close()

    def _initialize_schema(self) -> None:
        """Создать таблицы, индексы и включить WAL-журнал."""
        try:
            with self._connection() as connection:
                connection.execute("PRAGMA journal_mode = WAL")
                connection.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS generations (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        parent_id INTEGER NULL REFERENCES generations(id)
                            ON DELETE CASCADE,
                        image_path TEXT NOT NULL,
                        prompt TEXT NOT NULL,
                        negative_prompt TEXT NOT NULL DEFAULT '',
                        model TEXT NOT NULL,
                        aspect_ratio TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        deleted_at TEXT NULL,
                        media_type TEXT NOT NULL DEFAULT 'image',
                        duration INTEGER NULL,
                        resolution TEXT NULL
                    );
                    CREATE TABLE IF NOT EXISTS generation_references (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        generation_id INTEGER NOT NULL
                            REFERENCES generations(id) ON DELETE CASCADE,
                        order_index INTEGER NOT NULL,
                        file_path TEXT NOT NULL,
                        original_name TEXT NULL,
                        kind TEXT NOT NULL DEFAULT 'image',
                        mime_type TEXT NOT NULL DEFAULT 'image/png',
                        UNIQUE(generation_id, order_index)
                    );
                    CREATE TABLE IF NOT EXISTS schema_meta (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_generations_parent
                        ON generations(parent_id);
                    CREATE INDEX IF NOT EXISTS idx_generations_created
                        ON generations(created_at DESC);
                    """
                )
                self._ensure_column(
                    connection, "generations", "media_type",
                    "TEXT NOT NULL DEFAULT 'image'",
                )
                self._ensure_column(connection, "generations", "duration", "INTEGER NULL")
                self._ensure_column(
                    connection, "generations", "resolution", "TEXT NULL"
                )
                self._ensure_column(
                    connection, "generation_references", "kind",
                    "TEXT NOT NULL DEFAULT 'image'",
                )
                self._ensure_column(
                    connection, "generation_references", "mime_type",
                    "TEXT NOT NULL DEFAULT 'image/png'",
                )
                self._ensure_column(connection, "generations", "job_id", "TEXT NULL")
                self._ensure_column(
                    connection, "generations", "job_polling_url", "TEXT NULL"
                )
                self._ensure_column(
                    connection, "generations", "job_status", "TEXT NULL"
                )
                self._ensure_column(
                    connection, "generations", "job_progress", "INTEGER NULL"
                )
                self._ensure_column(
                    connection, "generations", "job_error", "TEXT NULL"
                )
                self._ensure_column(
                    connection, "generations", "job_updated_at", "TEXT NULL"
                )
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_generations_job_status "
                    "ON generations(job_status)"
                )
                connection.execute(
                    """INSERT INTO schema_meta(key, value)
                       VALUES ('schema_version', '3')
                       ON CONFLICT(key) DO UPDATE SET value = excluded.value"""
                )
        except sqlite3.Error:
            raise

    @staticmethod
    def _ensure_column(
        connection: sqlite3.Connection, table: str, column: str, definition: str
    ) -> None:
        """Добавить колонку в старую базу, если миграция ещё не выполнялась."""
        existing = {
            str(row["name"])
            for row in connection.execute(f"PRAGMA table_info({table})").fetchall()
        }
        if column not in existing:
            connection.execute(
                f"ALTER TABLE {table} ADD COLUMN {column} {definition}"
            )

    def _relative_path(self, path: Path) -> str:
        """Преобразовать путь в путь относительно каталога приложения."""
        return path.resolve().relative_to(self.storage.app_dir.resolve()).as_posix()

    def _absolute_path(self, relative_path: str) -> Path:
        return self.storage.app_dir / Path(relative_path)

    @staticmethod
    def _kind_for_path(path: Path) -> Literal["image", "audio", "video"]:
        """Определить MIME-категорию по расширению референса."""
        suffix = path.suffix.lower()
        if suffix in {".mp3", ".wav", ".ogg"}:
            return "audio"
        if suffix == ".mp4":
            return "video"
        return "image"

    @staticmethod
    def _mime_type_for_path(path: Path) -> str | None:
        """Получить стабильный MIME для поддерживаемых форматов референсов."""
        mime_types = {
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
            ".mp3": "audio/mpeg",
            ".wav": "audio/wav",
            ".ogg": "audio/ogg",
            ".mp4": "video/mp4",
        }
        return mime_types.get(path.suffix.lower()) or mimetypes.guess_type(path.name)[0]

    def _save_png(self, image_bytes: bytes, destination: Path) -> None:
        """Проверить изображение и сохранить его в нормализованном PNG."""
        image = QImage.fromData(image_bytes)
        if image.isNull():
            raise ValueError("Файл не является корректным изображением.")
        destination.parent.mkdir(parents=True, exist_ok=True)
        if not image.save(str(destination), "PNG"):
            raise OSError(f"Не удалось сохранить изображение: {destination}")

    def _insert_reference(
        self,
        connection: sqlite3.Connection,
        generation_id: int,
        image_bytes: bytes,
        original_name: str | None,
        kind: Literal["image", "audio", "video"] = "image",
        mime_type: str | None = None,
    ) -> int:
        row = connection.execute(
            """SELECT COALESCE(MAX(order_index), -1) + 1
               FROM generation_references WHERE generation_id = ?""",
            (generation_id,),
        ).fetchone()
        order_index = int(row[0])
        if kind not in {"image", "audio", "video"}:
            raise ValueError(f"Неподдерживаемый тип референса: {kind}")
        inferred_mime = mime_type or mimetypes.guess_type(original_name or "")[0]
        if inferred_mime is None:
            inferred_mime = {
                "image": "image/png",
                "audio": "audio/mpeg",
                "video": "video/mp4",
            }[kind]
        extension = Path(original_name).suffix.lower() if original_name else ""
        if extension not in {
            ".png", ".jpg", ".jpeg", ".webp", ".mp3", ".wav", ".ogg", ".mp4"
        }:
            extension = mimetypes.guess_extension(inferred_mime) or {
            "image": ".png", "audio": ".mp3", "video": ".mp4"
            }[kind]
        if extension == ".jpe":
            extension = ".jpg"
        destination = self.storage.references_dir / (
            f"{generation_id}_{order_index}{extension}"
        )
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(image_bytes)
        relative_path = self._relative_path(destination)
        try:
            cursor = connection.execute(
                """INSERT INTO generation_references
                   (generation_id, order_index, file_path, original_name, kind, mime_type)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    generation_id, order_index, relative_path, original_name,
                    kind, inferred_mime,
                ),
            )
        except sqlite3.Error:
            destination.unlink(missing_ok=True)
            raise
        return int(cursor.lastrowid)

    def create_draft(
        self,
        parent_id: int | None,
        prompt: str,
        negative_prompt: str,
        model: str,
        aspect_ratio: str,
        reference_paths: list[str],
        media_type: Literal["image", "video"] = "image",
        duration: int | None = None,
        resolution: str | None = None,
    ) -> int:
        """Создать черновик и скопировать его референсы в каталог приложения."""
        copied_files: list[Path] = []
        try:
            with self._connection() as connection:
                cursor = connection.execute(
                    """INSERT INTO generations
                       (parent_id, image_path, prompt, negative_prompt, model,
                        aspect_ratio, created_at, media_type, duration, resolution)
                       VALUES (?, '', ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        parent_id,
                        prompt,
                        negative_prompt,
                        model,
                        aspect_ratio,
                        datetime.now().isoformat(timespec="seconds"),
                        media_type,
                        duration,
                        resolution,
                    ),
                )
                generation_id = int(cursor.lastrowid)
                for source in reference_paths:
                    source_path = Path(source)
                    image_bytes = source_path.read_bytes()
                    reference_id = self._insert_reference(
                        connection,
                        generation_id,
                        image_bytes,
                        source_path.name,
                        kind=self._kind_for_path(source_path),
                        mime_type=self._mime_type_for_path(source_path),
                    )
                    row = connection.execute(
                        "SELECT file_path FROM generation_references WHERE id = ?",
                        (reference_id,),
                    ).fetchone()
                    copied_files.append(self._absolute_path(str(row["file_path"])))
            return generation_id
        except Exception:
            for path in copied_files:
                path.unlink(missing_ok=True)
            raise

    def update_result(
        self,
        generation_id: int,
        image_bytes: bytes,
        media_type: Literal["image", "video"] = "image",
        duration: int | None = None,
        resolution: str | None = None,
        result_path: Path | None = None,
    ) -> str:
        """Сохранить результат черновика и вернуть абсолютный путь к файлу."""
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        suffix = ".mp4" if media_type == "video" else ".png"
        destination = result_path or self.storage.output_dir / (
            f"{generation_id}_{timestamp}{suffix}"
        )
        if destination.resolve().parent != self.storage.output_dir.resolve():
            raise ValueError("Файл результата должен находиться в output/.")
        old_path: str | None = None
        try:
            if result_path is None:
                if media_type == "video":
                    if not image_bytes:
                        raise ValueError("Сервер вернул пустой видеофайл.")
                    destination.write_bytes(image_bytes)
                else:
                    self._save_png(image_bytes, destination)
            relative_path = self._relative_path(destination)
            with self._connection() as connection:
                row = connection.execute(
                    "SELECT image_path FROM generations WHERE id = ?",
                    (generation_id,),
                ).fetchone()
                if row is None:
                    raise ValueError(f"Генерация {generation_id} не найдена.")
                old_path = str(row["image_path"]) or None
                connection.execute(
                    """UPDATE generations
                       SET image_path = ?, media_type = ?, duration = ?, resolution = ?
                       WHERE id = ?""",
                    (relative_path, media_type, duration, resolution, generation_id),
                )
        except Exception:
            destination.unlink(missing_ok=True)
            raise
        if old_path and old_path != relative_path:
            self._delete_if_unreferenced(old_path)
        return str(destination)

    def save_video_job(
        self,
        generation_id: int,
        job_id: str,
        polling_url: str | None,
        status: str = "pending",
    ) -> None:
        """Сохранить идентификаторы и начальный статус асинхронного видео."""
        with self._connection() as connection:
            connection.execute(
                """UPDATE generations
                   SET job_id=?, job_polling_url=?, job_status=?,
                       job_updated_at=datetime('now')
                   WHERE id=?""",
                (job_id, polling_url, status, generation_id),
            )

    def update_video_job(
        self,
        generation_id: int,
        status: str,
        progress: int | None = None,
        error: str | None = None,
    ) -> None:
        """Обновить статус или ошибку незавершённой задачи видео."""
        with self._connection() as connection:
            connection.execute(
                """UPDATE generations
                   SET job_status=?, job_progress=?, job_error=?,
                       job_updated_at=datetime('now')
                   WHERE id=?""",
                (status, progress, error, generation_id),
            )

    def clear_video_job(self, generation_id: int) -> None:
        """Очистить поля job после получения финального результата."""
        with self._connection() as connection:
            connection.execute(
                """UPDATE generations
                   SET job_id=NULL, job_polling_url=NULL, job_status=NULL,
                       job_progress=NULL, job_error=NULL
                   WHERE id=?""",
                (generation_id,),
            )

    def list_pending_video_jobs(self) -> list[dict[str, Any]]:
        """Получить незавершённые видео-задачи для восстановления при старте."""
        with self._connection() as connection:
            rows = connection.execute(
                """SELECT * FROM generations
                   WHERE media_type='video'
                     AND job_status IN ('pending','in_progress')
                     AND image_path=''
                   ORDER BY created_at"""
            ).fetchall()
            return [dict(row) for row in rows]

    def finish_video_job(
        self,
        generation_id: int,
        status: str,
        progress: int | None = None,
        error: str | None = None,
    ) -> None:
        """Фиксировать финальный статус видео, приводя completed к progress=100."""
        if status == "completed":
            progress = 100
            error = None
        self.update_video_job(generation_id, status, progress, error)

    def update_draft(
        self,
        generation_id: int,
        prompt: str,
        negative_prompt: str,
        model: str,
        aspect_ratio: str,
        media_type: Literal["image", "video"] = "image",
        duration: int | None = None,
        resolution: str | None = None,
    ) -> None:
        """Обновить параметры черновика перед запуском генерации."""
        with self._connection() as connection:
            cursor = connection.execute(
                """UPDATE generations
                   SET prompt = ?, negative_prompt = ?, model = ?, aspect_ratio = ?,
                       media_type = ?, duration = ?, resolution = ?
                   WHERE id = ? AND image_path = ''""",
                (
                    prompt, negative_prompt, model, aspect_ratio,
                    media_type, duration, resolution, generation_id,
                ),
            )
            if cursor.rowcount == 0:
                exists = connection.execute(
                    "SELECT 1 FROM generations WHERE id = ?", (generation_id,)
                ).fetchone()
                if exists is None:
                    raise ValueError(f"Генерация {generation_id} не найдена.")

    def add_reference(
        self,
        generation_id: int,
        image_bytes: bytes,
        original_name: str | None,
        kind: Literal["image", "audio", "video"] = "image",
        mime_type: str | None = None,
    ) -> int:
        """Сохранить копию референса и вернуть её идентификатор."""
        created_path: Path | None = None
        try:
            with self._connection() as connection:
                reference_id = self._insert_reference(
                    connection, generation_id, image_bytes, original_name,
                    kind, mime_type,
                )
                row = connection.execute(
                    "SELECT file_path FROM generation_references WHERE id = ?",
                    (reference_id,),
                ).fetchone()
                created_path = self._absolute_path(str(row["file_path"]))
            return reference_id
        except Exception:
            if created_path is not None:
                created_path.unlink(missing_ok=True)
            raise

    def remove_reference(self, reference_id: int) -> None:
        """Удалить запись референса и, если больше не используется, его файл."""
        relative_path: str | None = None
        with self._connection() as connection:
            row = connection.execute(
                "SELECT file_path FROM generation_references WHERE id = ?",
                (reference_id,),
            ).fetchone()
            if row is None:
                return
            relative_path = str(row["file_path"])
            connection.execute(
                "DELETE FROM generation_references WHERE id = ?", (reference_id,)
            )
        if relative_path:
            self._delete_if_unreferenced(relative_path)

    def clear_references(self, generation_id: int) -> None:
        """Удалить все референсы выбранной генерации и их файлы."""
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT file_path FROM generation_references WHERE generation_id = ?",
                (generation_id,),
            ).fetchall()
            connection.execute(
                "DELETE FROM generation_references WHERE generation_id = ?",
                (generation_id,),
            )
        for row in rows:
            self._delete_if_unreferenced(str(row["file_path"]))

    def delete_subtree(self, generation_id: int) -> None:
        """Удалить узел с потомками и очистить больше не используемые файлы."""
        with self._connection() as connection:
            rows = connection.execute(
                """
                WITH RECURSIVE subtree(id) AS (
                    SELECT id FROM generations WHERE id = ?
                    UNION ALL
                    SELECT generations.id FROM generations
                    JOIN subtree ON generations.parent_id = subtree.id
                )
                SELECT image_path AS file_path FROM generations
                    WHERE id IN (SELECT id FROM subtree) AND image_path != ''
                UNION
                SELECT file_path FROM generation_references
                    WHERE generation_id IN (SELECT id FROM subtree)
                """,
                (generation_id,),
            ).fetchall()
            connection.execute("DELETE FROM generations WHERE id = ?", (generation_id,))
        for row in rows:
            self._delete_if_unreferenced(str(row["file_path"]))

    def _delete_if_unreferenced(self, relative_path: str) -> None:
        """Удалить файл только если он больше не указан в базе."""
        with self._connection() as connection:
            used = connection.execute(
                """SELECT 1 FROM generations WHERE image_path = ?
                   UNION ALL
                   SELECT 1 FROM generation_references WHERE file_path = ?
                   LIMIT 1""",
                (relative_path, relative_path),
            ).fetchone()
        if used:
            return
        path = self._absolute_path(relative_path).resolve()
        root = self.storage.app_dir.resolve()
        if root not in path.parents:
            self.logger(f"Пропущено удаление файла вне каталога приложения: {path}")
            return
        path.unlink(missing_ok=True)

    def _generation_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        """Преобразовать строку БД в словарь с абсолютным путём к результату."""
        result = dict(row)
        relative_path = result["image_path"]
        result["image_path_rel"] = relative_path
        result["image_path"] = (
            str(self._absolute_path(relative_path)) if relative_path else ""
        )
        return result

    def get_node(self, generation_id: int) -> dict[str, Any] | None:
        """Получить один узел дерева или вернуть None, если его нет."""
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM generations WHERE id = ?", (generation_id,)
            ).fetchone()
        return self._generation_dict(row) if row else None

    def get_children(self, parent_id: int | None) -> list[dict[str, Any]]:
        """Получить непосредственных детей заданного узла либо корни."""
        with self._connection() as connection:
            if parent_id is None:
                rows = connection.execute(
                    """SELECT * FROM generations WHERE parent_id IS NULL
                       ORDER BY created_at DESC, id DESC"""
                ).fetchall()
            else:
                rows = connection.execute(
                    """SELECT * FROM generations WHERE parent_id = ?
                       ORDER BY created_at DESC, id DESC""",
                    (parent_id,),
                ).fetchall()
        return [self._generation_dict(row) for row in rows]

    def get_references(self, generation_id: int) -> list[dict[str, Any]]:
        """Получить референсы генерации в порядке их добавления."""
        with self._connection() as connection:
            rows = connection.execute(
                """SELECT * FROM generation_references
                   WHERE generation_id = ? ORDER BY order_index""",
                (generation_id,),
            ).fetchall()
        references: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["file_path_rel"] = item["file_path"]
            item["file_path"] = str(self._absolute_path(item["file_path"]))
            references.append(item)
        return references

    def get_full_tree(self) -> list[dict[str, Any]]:
        """Вернуть все корневые узлы с вложенными потомками."""
        def attach_children(node: dict[str, Any]) -> dict[str, Any]:
            node["children"] = [
                attach_children(child) for child in self.get_children(node["id"])
            ]
            return node

        return [attach_children(node) for node in self.get_children(None)]

    def list_recent(self, limit: int = 20) -> list[dict[str, Any]]:
        """Получить последние завершённые генерации."""
        with self._connection() as connection:
            rows = connection.execute(
                """SELECT * FROM generations WHERE image_path != ''
                   ORDER BY created_at DESC, id DESC LIMIT ?""",
                (max(0, limit),),
            ).fetchall()
        return [self._generation_dict(row) for row in rows]

    def import_legacy_history(self, entries: list[dict[str, Any]]) -> None:
        """Импортировать старые записи JSON как отдельные корневые узлы."""
        try:
            with self._connection() as connection:
                for entry in entries:
                    image_value = entry.get("image_path")
                    if not isinstance(image_value, str) or not image_value:
                        continue
                    source = Path(image_value)
                    if not source.is_absolute():
                        source = self.storage.app_dir / source
                    if not source.is_file():
                        continue
                    try:
                        relative_path = self._relative_path(source)
                    except ValueError:
                        destination = self.storage.output_dir / source.name
                        suffix = 1
                        while destination.exists():
                            destination = self.storage.output_dir / (
                                f"{source.stem}_{suffix}{source.suffix}"
                            )
                            suffix += 1
                        destination.write_bytes(source.read_bytes())
                        relative_path = self._relative_path(destination)
                    connection.execute(
                        """INSERT INTO generations
                           (parent_id, image_path, prompt, negative_prompt, model,
                            aspect_ratio, created_at)
                           VALUES (NULL, ?, ?, ?, ?, ?, ?)""",
                        (
                            relative_path,
                            str(entry.get("prompt", "")),
                            str(entry.get("negative_prompt", "")),
                            str(entry.get("model", "")),
                            str(entry.get("aspect_ratio", "")),
                            str(entry.get("created_at") or datetime.now().isoformat(
                                timespec="seconds"
                            )),
                        ),
                    )
        except sqlite3.Error:
            raise
