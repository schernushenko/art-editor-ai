"""HTTP-клиент для OpenAI-совместимого шлюза KodikRouter."""

import base64
import binascii
import time
from typing import Callable, Optional

import requests

from core.models import GenerationConfig, GenerationRequest, GenerationResponse


class GenerationTimeoutError(RuntimeError):
    """Истекло локальное время ожидания ответа от API."""


class KodikClient:
    """Выполняет запросы генерации изображений к KodikRouter."""

    def __init__(
        self,
        config: GenerationConfig,
        timeout: int = 600,
        logger: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.config = config
        self.timeout = timeout
        self.logger = logger or (lambda _message: None)

    def generate_images(
        self,
        prompt: str,
        references: list[str],
        model: str,
        aspect_ratio: str,
        negative_prompt: str = "",
    ) -> list[bytes]:
        """Отправить запрос и декодировать полученные изображения."""
        base_url = self.config.base_url.rstrip("/")
        endpoint = f"{base_url}/images/generations"
        # KodikRouter валидирует каждый input_references как JSON-объект.
        payload = GenerationRequest(
            model=model,
            prompt=prompt,
            aspect_ratio=aspect_ratio,
            input_references=[
                {"type": "image_url", "image_url": {"url": reference}}
                for reference in references
            ],
            negative_prompt=negative_prompt,
        ).to_payload()

        started = time.monotonic()
        self.logger(f"POST {endpoint}")
        try:
            response = requests.post(
                endpoint,
                headers={
                    "Authorization": f"Bearer {self.config.api_key}",
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
                json=payload,
                timeout=self.timeout,
            )
        except requests.Timeout as exc:
            self.logger(
                f"Таймаут через {time.monotonic() - started:.1f} сек."
            )
            raise GenerationTimeoutError(
                f"Превышено время ожидания ответа ({self.timeout} сек.)."
            ) from exc
        except requests.ConnectionError as exc:
            self.logger(
                f"Ошибка соединения через {time.monotonic() - started:.1f} сек."
            )
            raise RuntimeError(f"Ошибка соединения: {exc}") from exc
        except requests.RequestException as exc:
            self.logger(
                f"Сбой запроса через {time.monotonic() - started:.1f} сек."
            )
            raise RuntimeError(f"Ошибка HTTP-запроса: {exc}") from exc

        self.logger(
            f"Статус ответа: {response.status_code}; "
            f"время: {time.monotonic() - started:.1f} сек."
        )
        if not response.ok:
            body = response.text[:500]
            try:
                response.raise_for_status()
            except requests.HTTPError as exc:
                raise RuntimeError(
                    f"HTTP {response.status_code}: "
                    f"{body or 'пустое тело ответа'}"
                ) from exc

        try:
            result = response.json()
        except ValueError as exc:
            raise RuntimeError("Сервер вернул некорректный JSON.") from exc

        entries = result.get("data") if isinstance(result, dict) else None
        if not isinstance(entries, list) or not entries:
            raise RuntimeError("В ответе API отсутствует непустой массив data.")

        images: list[bytes] = []
        for index, entry in enumerate(entries, start=1):
            encoded = entry.get("b64_json") if isinstance(entry, dict) else None
            if not isinstance(encoded, str) or not encoded:
                raise RuntimeError(
                    f"В ответе API отсутствует data[{index - 1}].b64_json."
                )
            try:
                images.append(base64.b64decode(encoded, validate=True))
            except (ValueError, binascii.Error) as exc:
                raise RuntimeError(
                    f"Изображение №{index} содержит некорректный base64."
                ) from exc
        return GenerationResponse(images).images
