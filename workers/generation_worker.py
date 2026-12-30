"""QThread-обёртка для запросов генерации."""

from dataclasses import asdict
from pathlib import Path
from typing import Callable
import time

import requests

from PySide6.QtCore import QThread, Signal

from core.api_client import (
    GenerationTimeoutError,
    KodikCatalogClient,
    KodikClient,
    KodikVideoClient,
)
from core.models import GenerationConfig


class GenerationWorker(QThread):
    """Выполняет сетевой запрос вне GUI-потока."""

    succeeded = Signal(list)
    failed = Signal(str)
    timed_out = Signal(str)
    log_message = Signal(str)

    def __init__(
        self,
        client: KodikClient,
        prompt: str,
        references: list[str],
        model: str,
        aspect_ratio: str,
        negative_prompt: str,
    ) -> None:
        super().__init__()
        self.client = client
        self.prompt = prompt
        self.references = references
        self.model = model
        self.aspect_ratio = aspect_ratio
        self.negative_prompt = negative_prompt

    def run(self) -> None:
        """Запустить запрос и передать результат через сигналы."""
        self.client.logger = self.log_message.emit
        try:
            images = self.client.generate_images(
                prompt=self.prompt,
                references=self.references,
                model=self.model,
                aspect_ratio=self.aspect_ratio,
                negative_prompt=self.negative_prompt,
            )
        except GenerationTimeoutError as exc:
            self.timed_out.emit(str(exc))
            return
        except Exception as exc:
            self.failed.emit(str(exc))
            return
        self.succeeded.emit(images)


class VideoGenerationWorker(QThread):
    """Создаёт video job и опрашивает её вне GUI-потока."""

    job_created = Signal(dict)
    status_updated = Signal(dict)
    succeeded = Signal(bytes)
    result_ready = Signal(bytes, str, int, str)
    failed = Signal(str)
    timed_out = Signal(str)
    log_message = Signal(str)

    def __init__(
        self,
        client: KodikVideoClient,
        prompt: str,
        references: list[dict[str, object]],
        model: str,
        duration: int,
        resolution: str,
        aspect_ratio: str,
        generate_audio: bool,
        negative_prompt: str,
        video_saver: Callable[[bytes, int], Path] | None = None,
    ) -> None:
        super().__init__()
        self.client = client
        self.prompt = prompt
        self.references = references
        self.model = model
        self.duration = duration
        self.resolution = resolution
        self.aspect_ratio = aspect_ratio
        self.generate_audio = generate_audio
        self.negative_prompt = negative_prompt
        self.video_saver = video_saver
        self.result_path: Path | None = None

    def run(self) -> None:
        """Создать задачу, сообщать статусы и передать готовый MP4."""
        self.client.logger = self.log_message.emit
        try:
            job = self.client.create_job(
                prompt=self.prompt,
                references=self.references,
                model=self.model,
                duration=self.duration,
                resolution=self.resolution,
                aspect_ratio=self.aspect_ratio,
                generate_audio=self.generate_audio,
                negative_prompt=self.negative_prompt,
            )
            self.job_created.emit(asdict(job))
            video_bytes = self.client.wait_for_completion(
                job.id,
                job.polling_url,
                lambda status: self.status_updated.emit(asdict(status)),
            )
            if self.video_saver is not None:
                self.result_path = self.video_saver(video_bytes, 1)
        except GenerationTimeoutError as exc:
            self.timed_out.emit(str(exc))
            return
        except Exception as exc:
            self.failed.emit(str(exc))
            return
        self.succeeded.emit(video_bytes)
        if self.result_path is not None:
            self.result_ready.emit(
                video_bytes, str(self.result_path), self.duration, self.resolution
            )


class ResumeVideoJobsWorker(QThread):
    """Последовательно восстанавливает незавершённые задачи видео."""

    job_updated = Signal(dict)
    log_message = Signal(str)
    finished_all = Signal()

    def __init__(
        self,
        client_factory: Callable[[GenerationConfig], KodikVideoClient],
        config: GenerationConfig,
        jobs: list[dict],
        video_saver: Callable[[bytes, int], Path],
        logger=None,
    ) -> None:
        super().__init__()
        self.client_factory = client_factory
        self.config = config
        self.jobs = jobs[:3]
        self.video_saver = video_saver
        self.logger = logger

    def run(self) -> None:
        """Опросить до трёх задач и передать результаты через сигналы."""
        client = self.client_factory(self.config)
        client.logger = self.log_message.emit
        for job in self.jobs:
            generation_id = int(job["id"])
            job_id = str(job.get("job_id") or "")
            polling_url = str(job.get("job_polling_url") or "")
            if not job_id:
                self.job_updated.emit({
                    "generation_id": generation_id,
                    "job_id": "",
                    "status": "failed",
                    "progress": None,
                    "error": "Не сохранён job_id задачи.",
                    "result_path": None,
                    "duration": job.get("duration"),
                    "resolution": job.get("resolution"),
                })
                continue

            try:
                existing_path = str(job.get("image_path") or "")
                if existing_path:
                    path = Path(existing_path)
                    if path.is_absolute() and path.is_file():
                        self.job_updated.emit({
                            "generation_id": generation_id,
                            "job_id": job_id,
                            "status": "completed",
                            "progress": 100,
                            "error": None,
                            "result_path": str(path),
                            "duration": job.get("duration"),
                            "resolution": job.get("resolution"),
                        })
                        continue
                for attempt in range(3):
                    try:
                        status = client.poll_status(job_id, polling_url or None)
                        break
                    except (GenerationTimeoutError, requests.RequestException, RuntimeError) as exc:
                        if attempt == 2:
                            raise
                        self.log_message.emit(
                            f"Повтор опроса video job {job_id}: {exc}"
                        )
                        time.sleep(2 * (attempt + 1))
                else:
                    continue

                progress = status.progress
                if status.status == "completed":
                    video_bytes = client.download_content(job_id)
                    result_path = self.video_saver(video_bytes, 1)
                    self.job_updated.emit({
                        "generation_id": generation_id,
                        "job_id": job_id,
                        "status": "completed",
                        "progress": 100,
                        "error": None,
                        "result_path": str(result_path),
                        "duration": job.get("duration"),
                        "resolution": job.get("resolution"),
                    })
                elif status.status == "failed":
                    self.job_updated.emit({
                        "generation_id": generation_id,
                        "job_id": job_id,
                        "status": "failed",
                        "progress": progress,
                        "error": status.error or "Задача видео завершилась ошибкой.",
                        "result_path": None,
                        "duration": job.get("duration"),
                        "resolution": job.get("resolution"),
                    })
                else:
                    status_name = status.status if status.status in {
                        "pending", "in_progress"
                    } else "in_progress"
                    self.job_updated.emit({
                        "generation_id": generation_id,
                        "job_id": job_id,
                        "status": status_name,
                        "progress": progress,
                        "error": None,
                        "result_path": None,
                        "duration": job.get("duration"),
                        "resolution": job.get("resolution"),
                    })
            except Exception as exc:
                self.log_message.emit(
                    f"Не удалось восстановить video job {job_id}: {exc}"
                )
            time.sleep(1)
        self.finished_all.emit()


class CatalogFetchWorker(QThread):
    """Фоново загружает изображения и видео-модели из каталога."""

    fetched = Signal(dict)
    log_message = Signal(str)
    finished = Signal()

    def __init__(
        self,
        config: GenerationConfig,
        request_logger: Callable[[str], None] | None = None,
    ) -> None:
        super().__init__()
        self.config = config
        self.request_logger = request_logger

    def run(self) -> None:
        """Получить каталоги обоих типов медиа и передать сырой формат."""
        client = KodikCatalogClient(
            self.config,
            logger=self.log_message.emit,
            request_logger=self.request_logger,
        )
        images = client.list_models("images")
        videos = client.list_models("videos")
        self.fetched.emit({
            "surfaces": {
                "images": [model.raw for model in images],
                "videos": [model.raw for model in videos],
            }
        })
        self.finished.emit()
