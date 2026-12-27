"""Главное окно Kodik Image Studio."""

import time
from datetime import datetime
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QSize, Qt, QTimer, QUrl
from PySide6.QtGui import (
    QDesktopServices,
    QDragEnterEvent,
    QDragMoveEvent,
    QDropEvent,
    QIcon,
    QImage,
    QPixmap,
    QGuiApplication,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)
from PySide6.QtGui import QDesktopServices, QGuiApplication

from core.api_client import KodikClient
from core.models import (
    GenerationConfig,
    GenerationHistoryItem,
    ReferenceImage,
)
from core.storage import AppStorage
from utils.images import create_thumbnail, file_to_data_uri
from workers.generation_worker import GenerationWorker


MODEL_LIMITS = {
    "black-forest-labs/flux-3-image": 10,
    "qwen/qwen-image-3-pro": 3,
}
DEFAULT_BASE_URL = "https://api.kodikrouter.ru/v1"
IMAGE_FILTER = "Images (*.png *.jpg *.jpeg *.webp)"


class ReferenceListWidget(QListWidget):
    """Список референсов с поддержкой перетаскивания файлов."""

    def __init__(
        self, on_files_dropped: Callable[[list[str]], None], parent=None
    ) -> None:
        super().__init__(parent)
        self.on_files_dropped = on_files_dropped
        self.setAcceptDrops(True)
        self.setDragDropMode(QListWidget.DragDropMode.DropOnly)
        self.setViewMode(QListWidget.ViewMode.IconMode)
        self.setIconSize(QSize(96, 96))
        self.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.setGridSize(QSize(150, 135))
        self.setMinimumHeight(155)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        paths = [
            url.toLocalFile()
            for url in event.mimeData().urls()
            if url.isLocalFile()
        ]
        if paths:
            self.on_files_dropped(paths)
            event.acceptProposedAction()
        else:
            super().dropEvent(event)


class PreviewLabel(QLabel):
    """Масштабируемая область просмотра изображения."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.source_pixmap = QPixmap()
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(320, 250)
        self.setText("Результат появится здесь")
        self.setStyleSheet("QLabel { background: #202124; color: #b8b8b8; }")

    def set_image(self, path: str | Path) -> None:
        self.source_pixmap = QPixmap(str(path))
        if self.source_pixmap.isNull():
            self.setText("Не удалось открыть изображение")
            return
        self._scale_image()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._scale_image()

    def _scale_image(self) -> None:
        if not self.source_pixmap.isNull():
            self.setPixmap(
                self.source_pixmap.scaled(
                    self.contentsRect().size(),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )


class MainWindow(QMainWindow):
    """Главное окно: подключение, генерация, предпросмотр и история."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Kodik Image Studio")
        self.resize(1180, 800)
        self.storage = AppStorage()
        self.references: list[ReferenceImage] = []
        self.history_items: list[GenerationHistoryItem] = []
        self.current_image_path: Path | None = None
        self.worker: GenerationWorker | None = None
        self._generation_timed_out = False
        self._generation_started_at: float | None = None
        self._previous_model_index = 0
        self.active_parameters: tuple[str, str, str, str] | None = None

        self._build_ui()
        self._load_settings()
        self._refresh_history()

    def _build_ui(self) -> None:
        """Создать все элементы интерфейса и связать их с обработчиками."""
        root = QWidget()
        root_layout = QVBoxLayout(root)
        splitter = QSplitter(Qt.Orientation.Horizontal)

        left_panel = QWidget()
        left_layout = QVBoxLayout(left_panel)
        connection_form = QFormLayout()
        self.base_url_edit = QLineEdit(DEFAULT_BASE_URL)
        self.api_key_edit = QLineEdit()
        self.api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.toggle_key_button = QPushButton("Показать")
        self.toggle_key_button.clicked.connect(self._toggle_api_key_visibility)
        key_row = QHBoxLayout()
        key_row.addWidget(self.api_key_edit)
        key_row.addWidget(self.toggle_key_button)
        key_widget = QWidget()
        key_widget.setLayout(key_row)
        self.remember_key_checkbox = QCheckBox("Запомнить ключ")
        connection_form.addRow("Base URL:", self.base_url_edit)
        connection_form.addRow("API Key:", key_widget)
        connection_form.addRow("", self.remember_key_checkbox)
        left_layout.addLayout(connection_form)

        self.model_combo = QComboBox()
        for model in MODEL_LIMITS:
            self.model_combo.addItem(model, model)
        self.aspect_combo = QComboBox()
        self.aspect_combo.addItems(["4:3", "16:9", "1:1", "3:2"])
        options_form = QFormLayout()
        options_form.addRow("Модель:", self.model_combo)
        options_form.addRow("Соотношение сторон:", self.aspect_combo)
        left_layout.addLayout(options_form)
        self.model_combo.currentIndexChanged.connect(self._on_model_changed)
        self.aspect_combo.currentTextChanged.connect(
            lambda value: self.storage.set_setting("aspect_ratio", value)
        )

        left_layout.addWidget(QLabel("Промпт:"))
        self.prompt_edit = QPlainTextEdit()
        self.prompt_edit.setPlaceholderText(
            "Опишите, что нужно сделать с референсами..."
        )
        self.prompt_edit.setMinimumHeight(110)
        left_layout.addWidget(self.prompt_edit)
        left_layout.addWidget(QLabel("Negative prompt (необязательно):"))
        self.negative_prompt_edit = QLineEdit()
        left_layout.addWidget(self.negative_prompt_edit)

        left_layout.addWidget(QLabel("Референсы:"))
        self.reference_list = ReferenceListWidget(self._add_reference_files)
        left_layout.addWidget(self.reference_list)
        reference_buttons = QHBoxLayout()
        add_button = QPushButton("Добавить изображения")
        add_button.clicked.connect(self._choose_reference_files)
        remove_button = QPushButton("Удалить выбранный")
        remove_button.clicked.connect(self._remove_selected_reference)
        clear_button = QPushButton("Очистить все")
        clear_button.clicked.connect(self._clear_references)
        reference_buttons.addWidget(add_button)
        reference_buttons.addWidget(remove_button)
        reference_buttons.addWidget(clear_button)
        left_layout.addLayout(reference_buttons)
        self.reference_count_label = QLabel()
        left_layout.addWidget(self.reference_count_label)

        self.generate_button = QPushButton("Сгенерировать")
        self.generate_button.clicked.connect(self._start_generation)
        left_layout.addWidget(self.generate_button)
        self.reset_generation_button = QPushButton(
            "Сбросить ожидание и разрешить повтор"
        )
        self.reset_generation_button.clicked.connect(
            self._reset_generation_lock
        )
        self.reset_generation_button.hide()
        left_layout.addWidget(self.reset_generation_button)
        left_layout.addStretch(1)

        right_panel = QWidget()
        right_layout = QVBoxLayout(right_panel)
        self.preview = PreviewLabel()
        right_layout.addWidget(self.preview, 3)
        action_row = QHBoxLayout()
        self.open_button = QPushButton("Открыть файл")
        self.open_button.clicked.connect(self._open_current_image)
        self.save_as_button = QPushButton("Сохранить как...")
        self.save_as_button.clicked.connect(self._save_current_image_as)
        self.copy_button = QPushButton("Копировать в буфер")
        self.copy_button.clicked.connect(self._copy_current_image)
        for button in (self.open_button, self.save_as_button, self.copy_button):
            button.setEnabled(False)
            action_row.addWidget(button)
        right_layout.addLayout(action_row)

        right_layout.addWidget(QLabel("История (последние 20):"))
        self.history_list = QListWidget()
        self.history_list.itemClicked.connect(self._show_history_item)
        right_layout.addWidget(self.history_list, 2)

        splitter.addWidget(left_panel)
        splitter.addWidget(right_panel)
        splitter.setStretchFactor(0, 4)
        splitter.setStretchFactor(1, 5)
        root_layout.addWidget(splitter, 1)

        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.hide()
        root_layout.addWidget(self.progress)
        self.progress_status = QLabel()
        self.progress_status.hide()
        root_layout.addWidget(self.progress_status)
        self.generation_timer = QTimer(self)
        self.generation_timer.setInterval(1000)
        self.generation_timer.timeout.connect(self._update_generation_status)
        root_layout.addWidget(QLabel("Лог:"))
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(500)
        self.log_view.setMaximumHeight(130)
        root_layout.addWidget(self.log_view)
        self.setCentralWidget(root)
        self._update_reference_count()

    def _load_settings(self) -> None:
        """Загрузить сохранённые значения настроек подключения и модели."""
        self.base_url_edit.setText(
            str(self.storage.get_setting("base_url", DEFAULT_BASE_URL))
        )
        model = str(
            self.storage.get_setting(
                "model", "black-forest-labs/flux-3-image"
            )
        )
        index = self.model_combo.findData(model)
        if index >= 0:
            self.model_combo.setCurrentIndex(index)
        aspect_ratio = str(self.storage.get_setting("aspect_ratio", "4:3"))
        aspect_index = self.aspect_combo.findText(aspect_ratio)
        if aspect_index >= 0:
            self.aspect_combo.setCurrentIndex(aspect_index)
        self.remember_key_checkbox.setChecked(
            self.storage.get_setting("remember_api_key", False) is True
            or str(self.storage.get_setting("remember_api_key", "false")).lower()
            == "true"
        )
        if self.remember_key_checkbox.isChecked():
            self.api_key_edit.setText(self.storage.load_api_key())

    def _log(self, message: str) -> None:
        """Добавить сообщение в лог с локальной временной меткой."""
        timestamp = datetime.now().strftime("%H:%M:%S")
        self.log_view.appendPlainText(f"[{timestamp}] {message}")

    def _toggle_api_key_visibility(self) -> None:
        visible = self.api_key_edit.echoMode() == QLineEdit.EchoMode.Password
        self.api_key_edit.setEchoMode(
            QLineEdit.EchoMode.Normal if visible else QLineEdit.EchoMode.Password
        )
        self.toggle_key_button.setText("Скрыть" if visible else "Показать")

    def _on_model_changed(self, index: int) -> None:
        if not hasattr(self, "model_combo"):
            return
        new_model = self.model_combo.itemData(index)
        limit = MODEL_LIMITS.get(new_model, 0)
        if len(self.references) > limit:
            QMessageBox.warning(
                self,
                "Слишком много референсов",
                f"Для модели {new_model} доступно не более {limit} референсов. "
                "Удалите лишние изображения перед сменой модели.",
            )
            self.model_combo.blockSignals(True)
            self.model_combo.setCurrentIndex(self._previous_model_index)
            self.model_combo.blockSignals(False)
            return
        self._previous_model_index = index
        self.storage.set_setting("model", new_model)
        self._update_reference_count()

    def _choose_reference_files(self) -> None:
        last_dir = str(self.storage.get_setting("last_reference_dir", ""))
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Выберите изображения", last_dir, IMAGE_FILTER
        )
        if paths:
            self._add_reference_files(paths)

    def _add_reference_files(self, paths: list[str]) -> None:
        limit = MODEL_LIMITS[self.model_combo.currentData()]
        accepted = 0
        last_accepted_dir = ""
        for path in paths:
            if len(self.references) >= limit:
                QMessageBox.warning(
                    self,
                    "Достигнут лимит",
                    f"Текущая модель поддерживает не более {limit} референсов.",
                )
                break
            image_path = Path(path)
            if image_path.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}:
                self._log(f"Пропущен неподдерживаемый формат: {image_path.name}")
                continue
            try:
                data_uri = file_to_data_uri(image_path)
                raw_data = image_path.read_bytes()
                thumbnail = create_thumbnail(raw_data)
            except (OSError, ValueError) as exc:
                QMessageBox.warning(
                    self, "Не удалось загрузить изображение", f"{image_path.name}: {exc}"
                )
                continue
            reference = ReferenceImage(image_path, data_uri)
            self.references.append(reference)
            item = QListWidgetItem(
                f"{image_path.name}\n{len(raw_data) / 1024:.1f} KB"
            )
            item.setIcon(QIcon(thumbnail))
            item.setData(Qt.ItemDataRole.UserRole, len(self.references) - 1)
            self.reference_list.addItem(item)
            accepted += 1
            last_accepted_dir = str(image_path.parent)
        if accepted:
            self.storage.set_setting(
                "last_reference_dir", last_accepted_dir
            )
        self._update_reference_count()

    def _remove_selected_reference(self) -> None:
        selected = sorted(
            self.reference_list.selectedItems(),
            key=lambda item: int(item.data(Qt.ItemDataRole.UserRole)),
            reverse=True,
        )
        for item in selected:
            index = int(item.data(Qt.ItemDataRole.UserRole))
            if 0 <= index < len(self.references):
                del self.references[index]
            self.reference_list.takeItem(self.reference_list.row(item))
        self._reindex_reference_items()
        self._update_reference_count()

    def _clear_references(self) -> None:
        self.references.clear()
        self.reference_list.clear()
        self._update_reference_count()

    def _reindex_reference_items(self) -> None:
        for index in range(self.reference_list.count()):
            self.reference_list.item(index).setData(Qt.ItemDataRole.UserRole, index)

    def _update_reference_count(self) -> None:
        if not hasattr(self, "reference_count_label"):
            return
        model = self.model_combo.currentData()
        self.reference_count_label.setText(
            f"{len(self.references)} / {MODEL_LIMITS[model]}"
        )

    def _start_generation(self) -> None:
        if self._generation_timed_out or (
            self.worker is not None and self.worker.isRunning()
        ):
            return
        api_key = self.api_key_edit.text().strip()
        prompt = self.prompt_edit.toPlainText().strip()
        model = self.model_combo.currentData()
        if not api_key:
            QMessageBox.warning(self, "Нужен API Key", "Введите API Key KodikRouter.")
            return
        if not prompt and not self.references:
            QMessageBox.warning(
                self,
                "Нужен промпт или референс",
                "Введите промпт или добавьте хотя бы один референс.",
            )
            return
        if len(self.references) > MODEL_LIMITS[model]:
            QMessageBox.warning(
                self, "Слишком много референсов", "Уменьшите число референсов."
            )
            return
        base_url = self.base_url_edit.text().strip().rstrip("/")
        if not base_url:
            QMessageBox.warning(self, "Нужен Base URL", "Введите адрес API.")
            return
        self.storage.set_setting("base_url", base_url)
        self.storage.set_setting("model", model)
        self.storage.set_setting("aspect_ratio", self.aspect_combo.currentText())
        self.storage.save_api_key(
            api_key, self.remember_key_checkbox.isChecked()
        )
        self._log(f"Начата генерация для модели {model}.")
        self.active_parameters = (
            prompt,
            model,
            self.aspect_combo.currentText(),
            self.negative_prompt_edit.text().strip(),
        )

        client = KodikClient(GenerationConfig(base_url, api_key))
        self.worker = GenerationWorker(
            client=client,
            prompt=prompt,
            references=[reference.data_uri for reference in self.references],
            model=model,
            aspect_ratio=self.active_parameters[2],
            negative_prompt=self.active_parameters[3],
        )
        self.worker.log_message.connect(self._log)
        self.worker.succeeded.connect(self._generation_succeeded)
        self.worker.failed.connect(self._generation_failed)
        self.worker.timed_out.connect(self._generation_timed_out_message)
        self.worker.finished.connect(self._worker_finished)
        self._generation_timed_out = False
        self._generation_started_at = time.monotonic()
        self._update_generation_status()
        self.progress_status.show()
        self.generation_timer.start()
        self.generate_button.setEnabled(False)
        self.reset_generation_button.hide()
        self.progress.show()
        self.worker.start()

    def _generation_succeeded(self, images: list) -> None:
        if self.active_parameters is None:
            self._generation_failed("Потеряны параметры активного запроса.")
            return
        prompt, model, aspect_ratio, negative_prompt = self.active_parameters
        first_path: Path | None = None
        try:
            for index, image_data in enumerate(images, start=1):
                image_path = self.storage.save_image(image_data, index)
                if first_path is None:
                    first_path = image_path
                history_item = GenerationHistoryItem(
                    image_path=str(image_path),
                    prompt=prompt,
                    model=model,
                    aspect_ratio=aspect_ratio,
                    created_at=datetime.now().isoformat(timespec="seconds"),
                    negative_prompt=negative_prompt,
                )
                self.history_items = self.storage.add_history(history_item)
        except (OSError, ValueError) as exc:
            self._log(f"Ошибка сохранения результата: {exc}")
            QMessageBox.critical(
                self, "Ошибка сохранения", f"Не удалось сохранить результат: {exc}"
            )
            return
        self._refresh_history()
        if first_path:
            self._set_current_image(first_path)
        self._log(f"Получено изображений: {len(images)}.")

    def _generation_failed(self, message: str) -> None:
        self._log(f"Ошибка генерации: {message}")
        QMessageBox.critical(self, "Ошибка генерации", message)

    def _generation_timed_out_message(self, message: str) -> None:
        self._generation_timed_out = True
        self.generation_timer.stop()
        self._log(
            f"{message} Сервер мог продолжить обработку запроса."
        )
        self.progress_status.setText(
            "Ответ не получен; сервер мог продолжить генерацию. "
            "Сбросьте ожидание только если хотите разрешить новый запрос."
        )
        QMessageBox.critical(
            self,
            "Таймаут генерации",
            f"{message}\n\nСервер мог продолжить обработку запроса. "
            "Новый запуск заблокирован, чтобы избежать дублирования.",
        )

    def _update_generation_status(self) -> None:
        if self._generation_started_at is None:
            return
        elapsed = int(time.monotonic() - self._generation_started_at)
        minutes, seconds = divmod(elapsed, 60)
        self.progress_status.setText(
            f"Ожидание ответа модели... прошло {minutes:02d}:{seconds:02d}"
        )

    def _reset_generation_lock(self) -> None:
        if self.worker is not None and self.worker.isRunning():
            return
        self._generation_timed_out = False
        self.generate_button.setEnabled(True)
        self.reset_generation_button.hide()
        self.progress_status.hide()

    def _worker_finished(self) -> None:
        self.generation_timer.stop()
        self._generation_started_at = None
        self.progress.hide()
        if self._generation_timed_out:
            self.reset_generation_button.setEnabled(True)
            self.reset_generation_button.show()
        else:
            self.generate_button.setEnabled(True)
            self.progress_status.hide()
        if self.worker is not None:
            self.worker.deleteLater()
            self.worker = None

    def _refresh_history(self) -> None:
        self.history_items = self.storage.load_history()
        self.history_list.clear()
        for index, entry in enumerate(self.history_items):
            image_path = Path(entry.image_path)
            prompt = entry.prompt.replace("\n", " ")
            if len(prompt) > 48:
                prompt = prompt[:45] + "..."
            title = (
                f"{image_path.name}\n{prompt or '(без промпта)'}\n"
                f"{entry.model} | {entry.created_at}"
            )
            item = QListWidgetItem(title)
            try:
                item.setIcon(QIcon(create_thumbnail(image_path.read_bytes(), 64)))
            except (OSError, ValueError):
                pass
            item.setData(Qt.ItemDataRole.UserRole, index)
            self.history_list.addItem(item)

    def _show_history_item(self, item: QListWidgetItem) -> None:
        index = int(item.data(Qt.ItemDataRole.UserRole))
        if not 0 <= index < len(self.history_items):
            return
        entry = self.history_items[index]
        self.prompt_edit.setPlainText(entry.prompt)
        self.negative_prompt_edit.setText(entry.negative_prompt)
        model_index = self.model_combo.findData(entry.model)
        if model_index >= 0:
            self.model_combo.setCurrentIndex(model_index)
        aspect_index = self.aspect_combo.findText(entry.aspect_ratio)
        if aspect_index >= 0:
            self.aspect_combo.setCurrentIndex(aspect_index)
        self._set_current_image(Path(entry.image_path))

    def _set_current_image(self, image_path: Path) -> None:
        self.current_image_path = image_path
        self.preview.set_image(image_path)
        enabled = not self.preview.source_pixmap.isNull()
        self.open_button.setEnabled(enabled)
        self.save_as_button.setEnabled(enabled)
        self.copy_button.setEnabled(enabled)

    def _open_current_image(self) -> None:
        if self.current_image_path:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.current_image_path)))

    def _save_current_image_as(self) -> None:
        if not self.current_image_path:
            return
        destination, _ = QFileDialog.getSaveFileName(
            self, "Сохранить изображение", self.current_image_path.name, IMAGE_FILTER
        )
        if destination:
            try:
                Path(destination).write_bytes(self.current_image_path.read_bytes())
            except OSError as exc:
                QMessageBox.critical(self, "Ошибка сохранения", str(exc))

    def _copy_current_image(self) -> None:
        if self.current_image_path:
            image = QImage(str(self.current_image_path))
            if not image.isNull():
                QGuiApplication.clipboard().setImage(image)

    def closeEvent(self, event) -> None:
        self.storage.set_setting("base_url", self.base_url_edit.text().strip())
        self.storage.set_setting("model", self.model_combo.currentData())
        self.storage.set_setting("aspect_ratio", self.aspect_combo.currentText())
        self.storage.save_api_key(
            self.api_key_edit.text().strip(),
            self.remember_key_checkbox.isChecked(),
        )
        if self.worker is not None and self.worker.isRunning():
            QMessageBox.information(
                self,
                "Запрос выполняется",
                "Дождитесь завершения генерации перед закрытием приложения.",
            )
            event.ignore()
            return
        event.accept()
