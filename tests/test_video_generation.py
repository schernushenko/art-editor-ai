"""Проверки видео API и SQLite-хранилища медиа."""

import json
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QUrl
import requests

from core.api_client import GenerationConfig, KodikClient, KodikVideoClient
from core.history_repo import HistoryRepository
from core.models import VideoGenerationRequest, VideoJob
from core.storage import AppStorage
from workers.generation_worker import VideoGenerationWorker


class FakeResponse:
    """Минимальный HTTP response для тестов без сетевого доступа."""

    def __init__(
        self, status_code: int, body: dict[str, object] | None = None,
        content: bytes = b"",
    ) -> None:
        self.status_code = status_code
        self.body = body
        self.content = content
        self.text = json.dumps(body) if body is not None else ""
        self.ok = 200 <= status_code < 400

    def json(self) -> dict[str, object]:
        if self.body is None:
            raise ValueError("JSON отсутствует")
        return self.body

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            from requests import HTTPError

            raise HTTPError("Ошибка запроса", response=self)


def make_storage(root: Path, existing_database: bool = False) -> AppStorage:
    """Создать AppStorage с путями в изолированном временном каталоге."""
    storage = AppStorage.__new__(AppStorage)
    storage.app_dir = root
    storage.output_dir = root / "output"
    storage.references_dir = root / "references"
    storage.history_db_path = root / "history.db"
    storage.history_path = root / "history.json"
    storage.api_log_path = root / "api_requests.log"
    storage._api_log_lock = threading.Lock()
    storage._history_db_existed = existing_database
    storage.output_dir.mkdir(exist_ok=True)
    storage.references_dir.mkdir(exist_ok=True)
    return storage


class VideoPayloadTests(unittest.TestCase):
    def test_video_request_builds_payload_and_optional_fields(self) -> None:
        request = VideoGenerationRequest(
            model="x-ai/grok-imagine-video-1.5",
            prompt="A moving scene",
            duration=8,
            resolution="1080p",
            aspect_ratio="16:9",
            generate_audio=True,
            input_references=[
                {"type": "audio_url", "audio_url": {"url": "data:audio/wav;base64,AA=="}}
            ],
        )
        payload = request.to_payload()

        self.assertEqual(payload["duration"], 8)
        self.assertTrue(payload["generate_audio"])
        self.assertEqual(payload["input_references"], request.input_references)
        self.assertNotIn("negative_prompt", payload)


class VideoClientTests(unittest.TestCase):
    def test_create_poll_and_download_video(self) -> None:
        client = KodikVideoClient(
            GenerationConfig("https://api.kodikrouter.ru/v1", "test-token"),
            poll_interval=0,
            poll_timeout=2,
        )
        accepted = FakeResponse(
            202,
            {
                "id": "job-1",
                "polling_url": "/v1/videos/job-1",
                "status": "pending",
            },
        )
        completed = FakeResponse(
            200, {"id": "job-1", "status": "completed", "progress": "100%"}
        )
        video = FakeResponse(200, content=b"mp4-content")

        with (
            patch("core.api_client.requests.post", return_value=accepted) as post,
            patch(
                "core.api_client.requests.get",
                side_effect=[completed, video],
            ) as get,
        ):
            job = client.create_job(
                "prompt",
                [{"type": "image_url", "image_url": {"url": "data:image/png;base64,AA=="}}],
                "model",
                5,
                "720p",
                "16:9",
                False,
                "",
            )
            statuses = []
            result = client.wait_for_completion(job.id, job.polling_url, statuses.append)

        self.assertEqual(result, b"mp4-content")
        self.assertEqual(statuses[0].progress, 100)
        self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer test-token")
        self.assertEqual(get.call_count, 2)

    def test_transient_poll_request_timeout_does_not_end_job(self) -> None:
        logs: list[str] = []
        client = KodikVideoClient(
            GenerationConfig("https://api.kodikrouter.ru/v1", "test-token"),
            poll_interval=0,
            poll_timeout=2,
            logger=logs.append,
        )
        completed = FakeResponse(
            200, {"id": "job-1", "status": "completed", "progress": 100}
        )
        video = FakeResponse(200, content=b"mp4-content")

        with patch(
            "core.api_client.requests.get",
            side_effect=[requests.Timeout("poll read timeout"), completed, video],
        ) as get:
            result = client.wait_for_completion(
                "job-1",
                "https://api.kodikrouter.ru/v1/videos/job-1",
                lambda _job: None,
            )

        self.assertEqual(result, b"mp4-content")
        self.assertEqual(get.call_count, 3)
        self.assertTrue(any("ожидание задачи продолжается" in line for line in logs))

    def test_external_polling_url_is_rejected(self) -> None:
        client = KodikVideoClient(
            GenerationConfig("https://api.kodikrouter.ru/v1", "token")
        )
        with self.assertRaises(ValueError):
            client.poll_status("job-1", "https://other.example/status")


class ApiRequestLogTests(unittest.TestCase):
    def test_image_response_logs_status_and_count_without_base64(self) -> None:
        logs: list[str] = []
        file_logs: list[str] = []
        client = KodikClient(
            GenerationConfig("https://api.kodikrouter.ru/v1", "test-token"),
            logger=logs.append,
            request_logger=file_logs.append,
        )
        response = FakeResponse(
            200,
            {"data": [{"b64_json": "QUJD"}]},
        )

        with patch("core.api_client.requests.post", return_value=response):
            images = client.generate_images(
                "A test prompt",
                ["data:image/png;base64,QUJD"],
                "test-model",
                "1:1",
            )

        self.assertEqual(images, [b"ABC"])
        combined = "\n".join(file_logs)
        self.assertIn("HTTP status=200", combined)
        self.assertIn("A test prompt", combined)
        self.assertIn("количество=1", combined)
        self.assertNotIn("QUJD", combined)

    def test_storage_appends_timestamped_request_log(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            storage = make_storage(Path(temp))
            storage.append_api_log("Request POST /v1/images/generations")
            text = storage.api_log_path.read_text(encoding="utf-8")

            self.assertRegex(
                text,
                r"^\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\] "
                r"Request POST /v1/images/generations",
            )

    def test_storage_returns_local_file_url_for_media_path(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "reference with space.mp4"
            path.write_bytes(b"video")
            storage = AppStorage.__new__(AppStorage)

            media_url = QUrl(storage.get_media_url(path))

            self.assertTrue(media_url.isLocalFile())
            self.assertEqual(Path(media_url.toLocalFile()), path.resolve())


class VideoWorkerTests(unittest.TestCase):
    def test_worker_saves_video_outside_gui_thread_and_emits_result(self) -> None:
        class FakeClient:
            logger = None

            def create_job(self, **_kwargs: object) -> VideoJob:
                return VideoJob("job-2", "https://api.kodikrouter.ru/v1/videos/job-2", "pending")

            def wait_for_completion(self, *_args: object) -> bytes:
                return b"mp4-from-worker"

        application = QCoreApplication.instance() or QCoreApplication([])
        with tempfile.TemporaryDirectory() as temp:
            output_path = Path(temp) / "result.mp4"

            def save_video(data: bytes, _index: int) -> Path:
                output_path.write_bytes(data)
                return output_path

            worker = VideoGenerationWorker(
                client=FakeClient(),
                prompt="prompt",
                references=[],
                model="model",
                duration=5,
                resolution="720p",
                aspect_ratio="16:9",
                generate_audio=False,
                negative_prompt="",
                video_saver=save_video,
            )
            succeeded: list[bytes] = []
            worker.succeeded.connect(succeeded.append)
            worker.start()
            self.assertTrue(worker.wait(2000))
            application.processEvents()

            self.assertEqual(succeeded, [b"mp4-from-worker"])
            self.assertEqual(output_path.read_bytes(), b"mp4-from-worker")
            self.assertEqual(worker.result_path, output_path)


class HistoryMediaMigrationTests(unittest.TestCase):
    def test_existing_database_gets_media_columns_without_losing_rows(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            database = root / "history.db"
            connection = sqlite3.connect(database)
            connection.executescript(
                """
                CREATE TABLE generations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    parent_id INTEGER NULL REFERENCES generations(id) ON DELETE CASCADE,
                    image_path TEXT NOT NULL,
                    prompt TEXT NOT NULL,
                    negative_prompt TEXT NOT NULL DEFAULT '',
                    model TEXT NOT NULL,
                    aspect_ratio TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    deleted_at TEXT NULL
                );
                CREATE TABLE generation_references (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    generation_id INTEGER NOT NULL REFERENCES generations(id) ON DELETE CASCADE,
                    order_index INTEGER NOT NULL,
                    file_path TEXT NOT NULL,
                    original_name TEXT NULL,
                    UNIQUE(generation_id, order_index)
                );
                CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                INSERT INTO generations(image_path, prompt, model, aspect_ratio, created_at)
                    VALUES ('', 'existing draft', 'model', '16:9', '2026-01-01');
                """
            )
            connection.commit()
            connection.close()

            repository = HistoryRepository(make_storage(root, existing_database=True))
            node = repository.get_node(1)

            self.assertEqual(node["prompt"], "existing draft")
            self.assertEqual(node["media_type"], "image")
            self.assertIsNone(node["duration"])
            with repository._connection() as migrated:
                reference_columns = {
                    row["name"]
                    for row in migrated.execute(
                        "PRAGMA table_info(generation_references)"
                    )
                }
                version = migrated.execute(
                    "SELECT value FROM schema_meta WHERE key = 'schema_version'"
                ).fetchone()["value"]
            self.assertIn("kind", reference_columns)
            self.assertIn("mime_type", reference_columns)
            self.assertEqual(version, "3")

    def test_audio_reference_and_video_output_persist_media_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            storage = make_storage(root)
            audio_source = root / "voice.wav"
            audio_source.write_bytes(b"wav-data")
            repository = HistoryRepository(storage)

            generation_id = repository.create_draft(
                None,
                "video prompt",
                "",
                "x-ai/grok-imagine-video-1.5",
                "16:9",
                [str(audio_source)],
                media_type="video",
                duration=8,
                resolution="1080p",
            )
            reference = repository.get_references(generation_id)[0]
            output_path = storage.save_video(b"mp4-data")
            repository.update_result(
                generation_id,
                b"mp4-data",
                media_type="video",
                duration=8,
                resolution="1080p",
                result_path=output_path,
            )
            node = repository.get_node(generation_id)

            self.assertEqual(reference["kind"], "audio")
            self.assertEqual(reference["mime_type"], "audio/wav")
            self.assertEqual(Path(reference["file_path"]).read_bytes(), b"wav-data")
            self.assertEqual(node["media_type"], "video")
            self.assertEqual(node["duration"], 8)
            self.assertEqual(node["resolution"], "1080p")
            self.assertEqual(Path(node["image_path"]).read_bytes(), b"mp4-data")


if __name__ == "__main__":
    unittest.main()
