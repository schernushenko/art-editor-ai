"""Типизированные модели данных приложения."""

from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class GenerationRequest:
    """Параметры запроса генерации в формате KodikRouter."""

    model: str
    prompt: str
    aspect_ratio: str
    input_references: list[dict[str, object]] = field(default_factory=list)
    negative_prompt: str = ""
    response_format: str = "b64_json"

    def to_payload(self) -> dict[str, object]:
        """Преобразовать запрос в JSON-совместимый словарь."""
        payload: dict[str, object] = {
            "model": self.model,
            "prompt": self.prompt,
            "aspect_ratio": self.aspect_ratio,
            "response_format": self.response_format,
        }
        if self.input_references:
            payload["input_references"] = self.input_references
        if self.negative_prompt.strip():
            payload["negative_prompt"] = self.negative_prompt.strip()
        return payload


@dataclass(frozen=True)
class GenerationResponse:
    """Декодированные изображения из ответа API."""

    images: list[bytes]


@dataclass(frozen=True)
class ReferenceImage:
    """Изображение-референс, загруженное в память в виде data-URI."""

    path: Path
    data_uri: str


@dataclass(frozen=True)
class GenerationConfig:
    """Параметры подключения к KodikRouter."""

    base_url: str
    api_key: str


@dataclass(frozen=True)
class GenerationHistoryItem:
    """Сохранённые параметры и результат одной генерации."""

    image_path: str
    prompt: str
    model: str
    aspect_ratio: str
    created_at: str
    negative_prompt: str = ""
