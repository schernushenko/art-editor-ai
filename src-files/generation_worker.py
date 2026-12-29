"""QThread-обёртка для запросов генерации."""

from dataclasses import asdict
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QThread, Signal

from core.api_client import (
    GenerationTimeoutError,
    KodikClient,
    KodikVideoClient,
)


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
