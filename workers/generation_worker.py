"""QThread-обёртка для запросов генерации."""

from PySide6.QtCore import QThread, Signal

from core.api_client import GenerationTimeoutError, KodikClient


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
