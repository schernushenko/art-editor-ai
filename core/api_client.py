"""HTTP-клиент для OpenAI-совместимого шлюза KodikRouter."""

import base64
import binascii
import json
import time
from typing import Callable, NoReturn, Optional
from urllib.parse import quote, urljoin, urlsplit

import requests

from core.models import (
    GenerationConfig,
    GenerationRequest,
    GenerationResponse,
    ModelInfo,
    VideoGenerationRequest,
    VideoJob,
)


class GenerationTimeoutError(RuntimeError):
    """Истекло локальное время ожидания ответа от API."""


def _sanitize_request_payload(value: object) -> object:
    """Убрать из журнала base64-контент и оставить параметры запроса."""
    if isinstance(value, dict):
        sanitized: dict[str, object] = {}
        for key, item in value.items():
            if key in {"b64_json", "base64"}:
                sanitized[key] = "[binary data omitted]"
            else:
                sanitized[key] = _sanitize_request_payload(item)
        return sanitized
    if isinstance(value, list):
        return [_sanitize_request_payload(item) for item in value]
    if isinstance(value, str):
        if value.startswith("data:") and ";base64," in value:
            return "[data-URI binary omitted]"
        if len(value) > 10000:
            return "[long text omitted]"
    return value


class KodikCatalogClient:
    """Получает актуальный каталог моделей KodikRouter вне GUI-потока."""

    def __init__(
        self,
        config: GenerationConfig,
        timeout: int = 30,
        logger: Optional[Callable[[str], None]] = None,
        request_logger: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.config = config
        self.timeout = timeout
        self.logger = logger or (lambda _message: None)
        self.request_logger = request_logger

    def _log(self, message: str) -> None:
        self.logger(message)
        if self.request_logger is not None:
            self.request_logger(message)

    def _safe_error(self, message: str) -> str:
        key = self.config.api_key
        return message.replace(key, "[скрытый ключ]") if key else message

    def list_models(self, api_surface: str | None = None) -> list[ModelInfo]:
        """Загрузить модели каталога и не бросать исключение при сбое сети."""
        base_url = self.config.base_url.rstrip("/")
        endpoint = f"{base_url}/catalog/models"
        params: dict[str, object] = {"limit": 200}
        if api_surface:
            params["api_surfaces"] = api_surface
        started = time.monotonic()
        self._log(
            f"Запрос GET {endpoint}; params={json.dumps(params, ensure_ascii=False)}"
        )

        def request(with_auth: bool) -> requests.Response:
            headers = {
                "Accept": "application/json",
            }
            if with_auth and self.config.api_key:
                headers["Authorization"] = f"Bearer {self.config.api_key}"
            return requests.get(
                endpoint,
                params=params,
                headers=headers,
                timeout=self.timeout,
            )

        try:
            response = request(True)
            if response.status_code in {401, 403}:
                self._log(
                    f"Каталог ответил {response.status_code}; повтор без Authorization."
                )
                response = request(False)
            response.raise_for_status()
            body = response.json()
        except requests.Timeout as exc:
            self._log(f"Таймаут загрузки каталога: {self._safe_error(str(exc))}")
            return []
        except requests.ConnectionError as exc:
            self._log(f"Ошибка сети при загрузке каталога: {self._safe_error(str(exc))}")
            return []
        except requests.HTTPError as exc:
            self._log(f"Ошибка HTTP каталога: {self._safe_error(str(exc))}")
            return []
        except requests.RequestException as exc:
            self._log(f"Сбой запроса каталога: {self._safe_error(str(exc))}")
            return []
        except ValueError as exc:
            self._log(f"Каталог вернул некорректный JSON: {exc}")
            return []
        self._log(
            f"Ответ GET {endpoint}; HTTP status={response.status_code}; "
            f"время={time.monotonic() - started:.1f} сек."
        )

        entries = body.get("items") if isinstance(body, dict) else None
        if entries is None and isinstance(body, dict):
            entries = body.get("data")
        if not isinstance(entries, list):
            self._log("Ответ каталога не содержит массив items/data.")
            return []

        models: list[ModelInfo] = []
        for entry in entries:
            if isinstance(entry, dict):
                model = ModelInfo.from_dict(entry)
                if model.id:
                    models.append(model)
        self._log(
            f"Загружено моделей из каталога: {len(models)}"
            f"{' (' + api_surface + ')' if api_surface else ''}"
        )
        return models


class KodikClient:
    """Выполняет запросы генерации изображений к KodikRouter."""

    def __init__(
        self,
        config: GenerationConfig,
        timeout: int = 600,
        logger: Optional[Callable[[str], None]] = None,
        request_logger: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.config = config
        self.timeout = timeout
        self.logger = logger or (lambda _message: None)
        self.request_logger = request_logger

    def _log(self, message: str) -> None:
        self.logger(message)
        if self.request_logger is not None:
            self.request_logger(message)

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
        payload_text = json.dumps(
            _sanitize_request_payload(payload), ensure_ascii=False
        )
        self._log(f"Запрос POST {endpoint}; HTTP payload: {payload_text}")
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
            self._log(
                f"Таймаут через {time.monotonic() - started:.1f} сек."
            )
            raise GenerationTimeoutError(
                f"Превышено время ожидания ответа ({self.timeout} сек.)."
            ) from exc
        except requests.ConnectionError as exc:
            self._log(
                f"Ошибка соединения через {time.monotonic() - started:.1f} сек."
            )
            raise RuntimeError(f"Ошибка соединения: {exc}") from exc
        except requests.RequestException as exc:
            self._log(
                f"Сбой запроса через {time.monotonic() - started:.1f} сек."
            )
            raise RuntimeError(f"Ошибка HTTP-запроса: {exc}") from exc

        self._log(
            f"Ответ POST {endpoint}; HTTP status={response.status_code}; "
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
        self._log(
            f"Получен ответ с изображениями: HTTP 200, количество={len(images)} "
            "(binary image data omitted)."
        )
        return GenerationResponse(images).images


class KodikVideoClient:
    """Создаёт видео-задачи, опрашивает их состояние и скачивает MP4."""

    def __init__(
        self,
        config: GenerationConfig,
        poll_interval: float = 5.0,
        poll_timeout: int = 900,
        logger: Optional[Callable[[str], None]] = None,
        request_logger: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.config = config
        self.poll_interval = poll_interval
        self.poll_timeout = poll_timeout
        self.logger = logger or (lambda _message: None)
        self.request_logger = request_logger

    def _log(self, message: str) -> None:
        self.logger(message)
        if self.request_logger is not None:
            self.request_logger(message)

    @property
    def _base_url(self) -> str:
        return self.config.base_url.rstrip("/")

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.config.api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def _safe_error(self, message: str) -> str:
        """Удалить API key из сообщения, если сервер отразил его обратно."""
        key = self.config.api_key
        return message.replace(key, "[скрытый ключ]") if key else message

    def _request_error(
        self, operation: str, exc: requests.RequestException
    ) -> NoReturn:
        message = self._safe_error(str(exc))
        if isinstance(exc, requests.Timeout):
            self._log(f"{operation}: HTTP status=timeout; {message}")
            raise GenerationTimeoutError(
                f"Истекло время ожидания при выполнении операции: {operation}."
            ) from exc
        if isinstance(exc, requests.ConnectionError):
            self._log(f"{operation}: HTTP status=connection-error; {message}")
            raise RuntimeError(f"Ошибка соединения ({operation}): {message}") from exc
        if isinstance(exc, requests.HTTPError):
            response = exc.response
            status = response.status_code if response is not None else "?"
            detail = response.text[:500] if response is not None else message
            detail = self._safe_error(detail)
            self._log(f"{operation}: HTTP status={status}; {detail or message}")
            raise RuntimeError(
                f"HTTP {status} ({operation}): {detail or message}"
            ) from exc
        self._log(f"{operation}: HTTP status=request-error; {message}")
        raise RuntimeError(f"Ошибка HTTP-запроса ({operation}): {message}") from exc

    def _resolve_polling_url(self, polling_url: str | None, job_id: str) -> str:
        candidate = urljoin(
            f"{self._base_url}/",
            polling_url or f"videos/{quote(job_id, safe='')}",
        )
        base = urlsplit(self._base_url)
        resolved = urlsplit(candidate)
        if (
            resolved.scheme not in {"http", "https"}
            or resolved.scheme.lower() != base.scheme.lower()
            or resolved.netloc.lower() != base.netloc.lower()
        ):
            raise ValueError("polling_url должен указывать на сервер KodikRouter.")
        return candidate

    def _parse_job(
        self,
        body: object,
        job_id: str = "",
        polling_url: str = "",
    ) -> VideoJob:
        if not isinstance(body, dict):
            raise RuntimeError("Ответ API видео не является JSON-объектом.")
        data = body.get("data")
        if isinstance(data, dict):
            body = data
        found_id = body.get("id") or body.get("job_id") or job_id
        if not isinstance(found_id, (str, int)) or not str(found_id):
            raise RuntimeError("В ответе API видео отсутствует id задачи.")
        status = str(body.get("status", "pending")).lower()
        url = body.get("polling_url") or body.get("status_url") or polling_url
        if not isinstance(url, str) or not url:
            url = f"{self._base_url}/videos/{found_id}"
        progress_value = body.get("progress")
        try:
            progress = (
                int(str(progress_value).removesuffix("%"))
                if progress_value is not None
                else None
            )
        except (TypeError, ValueError):
            progress = None
        result_url = body.get("result_url")
        if not isinstance(result_url, str):
            result = body.get("result")
            if isinstance(result, dict):
                result_url = result.get("url")
            elif isinstance(body.get("output"), dict):
                result_url = body["output"].get("url")
            else:
                result_url = None
        error = body.get("error")
        if isinstance(error, dict):
            error = error.get("message") or str(error)
        return VideoJob(
            id=str(found_id),
            polling_url=self._resolve_polling_url(str(url), str(found_id)),
            status=status,
            progress=progress,
            result_url=str(result_url) if result_url else None,
            error=self._safe_error(str(error)) if error else None,
        )

    def create_job(
        self,
        prompt: str,
        references: list[dict[str, object]],
        model: str,
        duration: int,
        resolution: str,
        aspect_ratio: str,
        generate_audio: bool,
        negative_prompt: str,
    ) -> VideoJob:
        """Создать асинхронную задачу через POST /videos."""
        endpoint = f"{self._base_url}/videos"
        request = VideoGenerationRequest(
            model=model,
            prompt=prompt,
            negative_prompt=negative_prompt,
            duration=duration,
            resolution=resolution,
            aspect_ratio=aspect_ratio,
            generate_audio=generate_audio,
            input_references=references,
        )
        payload_text = json.dumps(
            _sanitize_request_payload(request.to_payload()), ensure_ascii=False
        )
        started = time.monotonic()
        self._log(f"Запрос POST {endpoint}; HTTP payload: {payload_text}")
        try:
            response = requests.post(
                endpoint,
                headers=self._headers(),
                json=request.to_payload(),
                timeout=60,
            )
            if response.status_code not in {200, 202}:
                response.raise_for_status()
                raise RuntimeError(
                    f"Неожиданный HTTP-статус при создании видео: "
                    f"{response.status_code}."
                )
            try:
                body = response.json()
            except requests.exceptions.JSONDecodeError as exc:
                raise RuntimeError("Сервер вернул некорректный JSON задачи.") from exc
            job = self._parse_job(body)
        except requests.exceptions.JSONDecodeError as exc:
            raise RuntimeError("Сервер вернул некорректный JSON задачи.") from exc
        except requests.RequestException as exc:
            self._request_error("создание video job", exc)
        except ValueError as exc:
            raise RuntimeError("Сервер вернул некорректный JSON задачи.") from exc
        self._log(
            f"Ответ POST {endpoint}; HTTP status={response.status_code}; "
            f"время={time.monotonic() - started:.1f} сек.; "
            f"создана video job {job.id}; статус={job.status}."
        )
        return job

    def poll_status(
        self, job_id: str, polling_url: str | None = None
    ) -> VideoJob:
        """Получить актуальный статус video job."""
        endpoint = self._resolve_polling_url(polling_url, job_id)
        started = time.monotonic()
        self._log(f"Запрос GET статус video job {job_id}; URL={endpoint}")
        try:
            response = requests.get(endpoint, headers=self._headers(), timeout=30)
            response.raise_for_status()
        except requests.exceptions.JSONDecodeError as exc:
            raise RuntimeError("Сервер вернул некорректный JSON статуса видео.") from exc
        except requests.RequestException as exc:
            self._request_error(f"опрос video job {job_id}", exc)
        try:
            job = self._parse_job(response.json(), job_id, endpoint)
            self._log(
                f"Ответ GET статус video job {job_id}; "
                f"HTTP status={response.status_code}; "
                f"время={time.monotonic() - started:.1f} сек.; "
                f"status={job.status}; progress={job.progress if job.progress is not None else 'unknown'}."
            )
            return job
        except requests.exceptions.JSONDecodeError as exc:
            raise RuntimeError("Сервер вернул некорректный JSON статуса видео.") from exc

    def download_content(self, job_id: str) -> bytes:
        """Скачать бинарный результат задачи в MP4."""
        safe_job_id = quote(job_id, safe="")
        endpoint = f"{self._base_url}/videos/{safe_job_id}/content"
        started = time.monotonic()
        self._log(f"Запрос GET video content для задачи {job_id}; URL={endpoint}")
        headers = {"Authorization": f"Bearer {self.config.api_key}"}
        try:
            response = requests.get(endpoint, headers=headers, timeout=120)
            response.raise_for_status()
        except requests.RequestException as exc:
            self._request_error(f"скачивание video job {job_id}", exc)
        if not response.content:
            raise RuntimeError("Сервер вернул пустой файл видео.")
        self._log(
            f"Ответ GET video content; HTTP status={response.status_code}; "
            f"время={time.monotonic() - started:.1f} сек.; "
            f"получен файл видео: {len(response.content)} байт "
            "(binary video data omitted)."
        )
        return response.content

    def wait_for_completion(
        self,
        job_id: str,
        polling_url: str,
        on_status: Callable[[VideoJob], None],
    ) -> bytes:
        """Опросить задачу до завершения и вернуть скачанный MP4."""
        started = time.monotonic()
        while True:
            if time.monotonic() - started >= self.poll_timeout:
                raise GenerationTimeoutError(
                    f"Видеогенерация не завершилась за {self.poll_timeout} сек."
                )
            try:
                job = self.poll_status(job_id, polling_url)
            except GenerationTimeoutError as exc:
                elapsed = time.monotonic() - started
                remaining = self.poll_timeout - elapsed
                if remaining <= 0:
                    raise GenerationTimeoutError(
                        f"Видеогенерация не завершилась за {self.poll_timeout} сек."
                    ) from exc
                self.logger(
                    f"Временный таймаут опроса video job {job_id}; "
                    "ожидание задачи продолжается."
                )
                time.sleep(min(self.poll_interval, remaining))
                continue
            on_status(job)
            if job.status == "completed":
                return self.download_content(job_id)
            if job.status == "failed":
                raise RuntimeError(job.error or f"Задача {job_id} завершилась ошибкой.")
            if job.status not in {"pending", "in_progress"}:
                raise RuntimeError(
                    f"Неизвестный статус задачи {job_id}: {job.status}."
                )
            time.sleep(min(self.poll_interval, max(
                0.0, self.poll_timeout - (time.monotonic() - started)
            )))
