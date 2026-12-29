"""Типизированные модели данных приложения."""

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any


class MediaType(str, Enum):
    """Тип медиафайла приложения."""

    IMAGE = "image"
    VIDEO = "video"
    AUDIO = "audio"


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
    """Референс, загруженный в память в виде data-URI."""

    path: Path
    data_uri: str
    reference_id: int | None = None
    kind: str = "image"
    mime_type: str = "image/png"


@dataclass(frozen=True)
class GenerationConfig:
    """Параметры подключения к KodikRouter."""

    base_url: str
    api_key: str


@dataclass(frozen=True)
class VideoGenerationRequest:
    """Параметры запроса создания видео в KodikRouter."""

    model: str
    prompt: str
    negative_prompt: str = ""
    duration: int = 5
    resolution: str = "720p"
    aspect_ratio: str = "16:9"
    generate_audio: bool = False
    input_references: list[dict[str, object]] = field(default_factory=list)

    def to_payload(self) -> dict[str, object]:
        """Собрать JSON-совместимый payload для POST /videos."""
        payload: dict[str, object] = {
            "model": self.model,
            "prompt": self.prompt,
            "duration": self.duration,
            "resolution": self.resolution,
            "aspect_ratio": self.aspect_ratio,
            "generate_audio": self.generate_audio,
        }
        if self.negative_prompt.strip():
            payload["negative_prompt"] = self.negative_prompt.strip()
        if self.input_references:
            payload["input_references"] = self.input_references
        return payload


@dataclass(frozen=True)
class VideoJob:
    """Состояние асинхронной задачи создания видео."""

    id: str
    polling_url: str
    status: str
    progress: int | None = None
    result_url: str | None = None
    error: str | None = None


@dataclass(frozen=True)
class ModelInfo:
    """Информация о модели из каталога KodikRouter."""

    id: str
    api_surface: str
    supported_parameters: list[str]
    max_references: int | None
    raw: dict[str, Any]

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ModelInfo":
        """Устойчиво преобразовать запись каталога в типизированную модель."""
        model_id = str(
            data.get("id") or data.get("model") or data.get("slug") or ""
        )

        surface = data.get("api_surface")
        if surface is None:
            surface = data.get("api_surfaces")
        if isinstance(surface, list):
            surface = surface[0] if surface else ""
        api_surface = str(surface or "")

        parameters = data.get("supported_parameters")
        if parameters is None:
            parameters = data.get("parameters")
        if isinstance(parameters, dict):
            supported = list(parameters.keys())
        elif isinstance(parameters, list):
            supported = [str(item) for item in parameters]
        else:
            supported = []

        max_references: int | None = None
        for key in (
            "max_references",
            "max_input_references",
            "max_references_count",
        ):
            value = data.get(key)
            if value is not None:
                try:
                    max_references = int(value)
                except (TypeError, ValueError):
                    pass
                break

        return cls(
            id=model_id,
            api_surface=api_surface,
            supported_parameters=supported,
            max_references=max_references,
            raw=dict(data),
        )


@dataclass(frozen=True)
class GenerationHistoryItem:
    """Сохранённые параметры и результат генерации."""

    image_path: str
    prompt: str
    model: str
    aspect_ratio: str
    created_at: str
    negative_prompt: str = ""
    media_type: str = "image"
    duration: int | None = None
    resolution: str | None = None
