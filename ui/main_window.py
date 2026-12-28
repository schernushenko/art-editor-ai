"""Главное окно Kodik Image Studio."""

import sqlite3
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QPoint, QSize, Qt, QTimer, QUrl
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
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSplitter,
    QStyle,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.api_client import KodikClient
from core.models import (
    GenerationConfig,
    ReferenceImage,
)
from core.history_repo import HistoryRepository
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

    def clear(self, text: str) -> None:
        """Очистить предпросмотр и показать заданную заглушку."""
        self.source_pixmap = QPixmap()
        self.setPixmap(QPixmap())
        self.setText(text)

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
        self.history: HistoryRepository | None = None
        self.active_draft_id: int | None = None
        self.selected_generation_id: int | None = None
        self._generation_node_id: int | None = None
        self._generation_parent_id: int | None = None
        self.current_image_path: Path | None = None
        self.worker: GenerationWorker | None = None
        self._generation_timed_out = False
        self._generation_started_at: float | None = None
        self._previous_model_index = 0
        self.active_parameters: tuple[str, str, str, str] | None = None

        self._build_ui()
        try:
            self.history = HistoryRepository(self.storage, self._log)
        except (sqlite3.Error, OSError, ValueError) as exc:
            self._log(f"Не удалось открыть историю генераций: {exc}")
            QMessageBox.critical(
                self, "Ошибка истории", f"Не удалось открыть базу истории: {exc}"
            )
        self._load_settings()
        if self.history is not None:
            self._refresh_tree()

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
        self.add_result_reference_button = QPushButton(
            "Добавить результат в референсы"
        )
        self.add_result_reference_button.clicked.connect(
            self._add_selected_result_as_reference
        )
        for button in (
            self.open_button,
            self.save_as_button,
            self.copy_button,
            self.add_result_reference_button,
        ):
            button.setEnabled(False)
            action_row.addWidget(button)
        right_layout.addLayout(action_row)

        right_layout.addWidget(QLabel("Дерево генераций"))
        self.history_tree = QTreeWidget()
        self.history_tree.setHeaderHidden(True)
        self.history_tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.history_tree.customContextMenuRequested.connect(
            self._show_history_context_menu
        )
        self.history_tree.itemExpanded.connect(self._load_tree_children)
        self.history_tree.currentItemChanged.connect(self._on_tree_selection_changed)
        right_layout.addWidget(self.history_tree, 2)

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
        if self.active_draft_id is not None and self.history is None:
            return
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
            if self.active_draft_id is not None and self.history is not None:
                try:
                    self.history.add_reference(
                        self.active_draft_id, raw_data, image_path.name
                    )
                except (sqlite3.Error, OSError, ValueError) as exc:
                    self._log(f"Не удалось сохранить референс: {exc}")
                    QMessageBox.critical(
                        self, "Ошибка референса", f"Не удалось сохранить файл: {exc}"
                    )
                    continue
            else:
                self.references.append(reference)
                item = QListWidgetItem(
                    f"{image_path.name}\n{len(raw_data) / 1024:.1f} KB"
                )
                item.setIcon(QIcon(thumbnail))
                item.setData(Qt.ItemDataRole.UserRole, len(self.references) - 1)
                self.reference_list.addItem(item)
            accepted += 1
            last_accepted_dir = str(image_path.parent)
        if self.active_draft_id is not None and accepted:
            self._load_draft_references(self.active_draft_id)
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
                reference = self.references[index]
                if (
                    reference.reference_id is not None
                    and self.history is not None
                ):
                    try:
                        self.history.remove_reference(reference.reference_id)
                    except (sqlite3.Error, OSError) as exc:
                        self._log(f"Не удалось удалить референс: {exc}")
                        QMessageBox.critical(
                            self, "Ошибка референса", str(exc)
                        )
                        continue
                del self.references[index]
            self.reference_list.takeItem(self.reference_list.row(item))
        self._reindex_reference_items()
        self._update_reference_count()

    def _clear_references(self) -> None:
        if self.active_draft_id is not None and self.history is not None:
            try:
                self.history.clear_references(self.active_draft_id)
            except (sqlite3.Error, OSError) as exc:
                self._log(f"Не удалось очистить референсы черновика: {exc}")
                QMessageBox.critical(self, "Ошибка референсов", str(exc))
                return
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
        if self.history is None:
            QMessageBox.critical(
                self, "Ошибка истории", "База истории недоступна."
            )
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
        try:
            selected = (
                self.history.get_node(self.selected_generation_id)
                if self.selected_generation_id is not None
                else None
            )
        except sqlite3.Error as exc:
            self._log(f"Не удалось прочитать черновик: {exc}")
            QMessageBox.critical(self, "Ошибка истории", str(exc))
            return
        if selected is not None and not selected["image_path"]:
            generation_id = int(selected["id"])
            self._generation_parent_id = selected["parent_id"]
        else:
            reference_paths = [str(reference.path) for reference in self.references]
            try:
                generation_id = self.history.create_draft(
                    None,
                    prompt,
                    self.active_parameters[3],
                    model,
                    self.active_parameters[2],
                    reference_paths,
                )
            except (sqlite3.Error, OSError, ValueError) as exc:
                self._log(f"Не удалось создать черновик генерации: {exc}")
                QMessageBox.critical(
                    self, "Ошибка истории", f"Не удалось создать черновик: {exc}"
                )
                return
            self._generation_parent_id = None
            self.active_draft_id = generation_id
            self._load_draft_references(generation_id)
        try:
            self.history.update_draft(
                generation_id,
                prompt,
                self.active_parameters[3],
                model,
                self.active_parameters[2],
            )
        except (sqlite3.Error, ValueError) as exc:
            self._log(f"Не удалось обновить черновик: {exc}")
            QMessageBox.critical(
                self, "Ошибка истории", f"Не удалось обновить черновик: {exc}"
            )
            return
        self._generation_node_id = generation_id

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

    def _generation_succeeded(self, images: list[bytes]) -> None:
        if self.active_parameters is None or self.history is None:
            self._generation_failed("Потеряны параметры активного запроса.")
            return
        if self._generation_node_id is None:
            self._generation_failed("Потерян идентификатор черновика.")
            return
        prompt, model, aspect_ratio, negative_prompt = self.active_parameters
        try:
            first_path = Path(
                self.history.update_result(self._generation_node_id, images[0])
            ) if images else None
            for image_data in images[1:]:
                sibling_id = self.history.create_draft(
                    self._generation_parent_id,
                    prompt,
                    negative_prompt,
                    model,
                    aspect_ratio,
                    [str(reference.path) for reference in self.references],
                )
                self.history.update_result(sibling_id, image_data)
        except (sqlite3.Error, OSError, ValueError) as exc:
            self._log(f"Ошибка сохранения результата: {exc}")
            QMessageBox.critical(
                self, "Ошибка сохранения", f"Не удалось сохранить результат: {exc}"
            )
            return
        self._refresh_tree(self._generation_node_id)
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

    def _refresh_tree(self, select_id: int | None = None) -> None:
        """Обновить корневые узлы дерева; потомки подгружаются при раскрытии."""
        if self.history is None:
            return
        self.history_tree.clear()
        try:
            for node in self.history.get_children(None):
                self.history_tree.addTopLevelItem(self._create_tree_item(node))
            if select_id is not None:
                self._select_tree_node(select_id)
        except (sqlite3.Error, OSError, ValueError) as exc:
            self._log(f"Не удалось обновить дерево генераций: {exc}")
            QMessageBox.critical(self, "Ошибка истории", str(exc))

    def _create_tree_item(self, node: dict[str, Any]) -> QTreeWidgetItem:
        generation_id = int(node["id"])
        title = f"ID {generation_id} | {node['model']} | {node['created_at']}"
        item = QTreeWidgetItem([title])
        item.setData(0, Qt.ItemDataRole.UserRole, generation_id)
        prompt = str(node["prompt"])
        references: list[dict[str, Any]] = []
        if self.history is not None:
            references = self.history.get_references(generation_id)
        names = [
            str(reference["original_name"] or Path(reference["file_path"]).name)
            for reference in references
        ]
        item.setToolTip(
            0,
            f"Промпт: {prompt or '(пусто)'}"
            + (f"\nРеференсы: {', '.join(names)}" if names else "\nРеференсы: нет"),
        )
        image_path = str(node["image_path"])
        if image_path and Path(image_path).is_file():
            try:
                item.setIcon(
                    0, QIcon(create_thumbnail(Path(image_path).read_bytes(), 64))
                )
            except (OSError, ValueError):
                pass
        else:
            item.setText(0, title + " | Черновик")
            item.setIcon(
                0, QApplication.style().standardIcon(QStyle.StandardPixmap.SP_FileIcon)
            )
        self._add_tree_placeholder(item)
        return item

    def _add_tree_placeholder(self, item: QTreeWidgetItem) -> None:
        placeholder = QTreeWidgetItem([""])
        placeholder.setData(0, Qt.ItemDataRole.UserRole + 1, True)
        item.addChild(placeholder)

    def _load_tree_children(self, item: QTreeWidgetItem) -> None:
        """Лениво загрузить непосредственных потомков раскрытого узла."""
        self._ensure_tree_children_loaded(item)

    def _ensure_tree_children_loaded(self, item: QTreeWidgetItem) -> None:
        if self.history is None:
            return
        if item.data(0, Qt.ItemDataRole.UserRole + 1) == "loaded":
            return
        try:
            while item.childCount():
                item.takeChild(0)
            parent_id = int(item.data(0, Qt.ItemDataRole.UserRole))
            for node in self.history.get_children(parent_id):
                item.addChild(self._create_tree_item(node))
            item.setData(0, Qt.ItemDataRole.UserRole + 1, "loaded")
        except (sqlite3.Error, OSError, ValueError) as exc:
            self._log(f"Не удалось загрузить потомков генерации: {exc}")
            QMessageBox.critical(self, "Ошибка истории", str(exc))

    def _select_tree_node(self, generation_id: int) -> None:
        if self.history is None:
            return
        node = self.history.get_node(generation_id)
        if node is None:
            return
        ancestry = [generation_id]
        parent_id = node["parent_id"]
        while parent_id is not None:
            ancestry.append(int(parent_id))
            parent = self.history.get_node(int(parent_id))
            if parent is None:
                break
            parent_id = parent["parent_id"]
        ancestry.reverse()
        current: QTreeWidgetItem | None = None
        for depth, item_id in enumerate(ancestry):
            if depth == 0:
                matches = [
                    self.history_tree.topLevelItem(index)
                    for index in range(self.history_tree.topLevelItemCount())
                ]
            else:
                assert current is not None
                self._ensure_tree_children_loaded(current)
                current.setExpanded(True)
                matches = [
                    current.child(index) for index in range(current.childCount())
                ]
            current = next(
                (
                    candidate for candidate in matches
                    if int(candidate.data(0, Qt.ItemDataRole.UserRole)) == item_id
                ),
                None,
            )
            if current is None:
                return
        if current is not None:
            self.history_tree.setCurrentItem(current)
            self.history_tree.scrollToItem(current)

    def _on_tree_selection_changed(self, current: QTreeWidgetItem | None) -> None:
        if (
            current is None
            or current.data(0, Qt.ItemDataRole.UserRole) is None
            or self.history is None
        ):
            self.selected_generation_id = None
            self.active_draft_id = None
            self.add_result_reference_button.setEnabled(False)
            return
        generation_id = int(current.data(0, Qt.ItemDataRole.UserRole))
        self.selected_generation_id = generation_id
        try:
            node = self.history.get_node(generation_id)
            if node is None:
                return
            image_path = str(node["image_path"])
            if image_path and Path(image_path).is_file():
                self._set_current_image(Path(image_path))
                self.add_result_reference_button.setEnabled(True)
                if self.active_draft_id is None:
                    self._clear_reference_list_without_persistence()
            else:
                self.current_image_path = None
                self.preview.clear("Черновик")
                self._set_image_actions_enabled(False)
                self.add_result_reference_button.setEnabled(False)
                self.active_draft_id = generation_id
                self._clear_reference_list_without_persistence()
                self._load_draft_fields(node)
                self._load_draft_references(generation_id)
        except (sqlite3.Error, OSError, ValueError) as exc:
            self._log(f"Не удалось открыть узел истории: {exc}")
            QMessageBox.critical(self, "Ошибка истории", str(exc))

    def _set_image_actions_enabled(self, enabled: bool) -> None:
        for button in (self.open_button, self.save_as_button, self.copy_button):
            button.setEnabled(enabled)

    def _clear_reference_list_without_persistence(self) -> None:
        self.references.clear()
        self.reference_list.clear()
        self._update_reference_count()

    def _load_draft_fields(self, node: dict[str, Any]) -> None:
        """Подставить параметры выбранного черновика в форму генерации."""
        self.prompt_edit.setPlainText(str(node["prompt"]))
        self.negative_prompt_edit.setText(str(node["negative_prompt"]))
        model_index = self.model_combo.findData(node["model"])
        if model_index >= 0:
            self.model_combo.setCurrentIndex(model_index)
        aspect_index = self.aspect_combo.findText(node["aspect_ratio"])
        if aspect_index >= 0:
            self.aspect_combo.setCurrentIndex(aspect_index)

    def _load_draft_references(self, generation_id: int) -> None:
        """Загрузить сохранённые референсы черновика в левую панель."""
        if self.history is None:
            return
        self.references.clear()
        self.reference_list.clear()
        try:
            references = self.history.get_references(generation_id)
        except sqlite3.Error as exc:
            self._log(f"Не удалось получить референсы черновика: {exc}")
            QMessageBox.critical(self, "Ошибка истории", str(exc))
            return
        for reference in references:
            path = Path(reference["file_path"])
            try:
                raw_data = path.read_bytes()
                data_uri = file_to_data_uri(path)
                thumbnail = create_thumbnail(raw_data)
            except (OSError, ValueError) as exc:
                self._log(f"Не удалось загрузить референс {path.name}: {exc}")
                continue
            self.references.append(
                ReferenceImage(path, data_uri, int(reference["id"]))
            )
            item = QListWidgetItem(
                f"{reference['original_name'] or path.name}\n"
                f"{len(raw_data) / 1024:.1f} KB"
            )
            item.setIcon(QIcon(thumbnail))
            item.setData(Qt.ItemDataRole.UserRole, len(self.references) - 1)
            self.reference_list.addItem(item)
        self._update_reference_count()

    def _show_history_context_menu(self, position: QPoint) -> None:
        item = self.history_tree.itemAt(position)
        if (
            item is None
            or item.data(0, Qt.ItemDataRole.UserRole) is None
            or self.history is None
        ):
            return
        self.history_tree.setCurrentItem(item)
        generation_id = int(item.data(0, Qt.ItemDataRole.UserRole))
        try:
            node = self.history.get_node(generation_id)
        except sqlite3.Error as exc:
            self._log(f"Не удалось открыть узел истории: {exc}")
            QMessageBox.critical(self, "Ошибка истории", str(exc))
            return
        if node is None:
            return
        menu = QMenu(self)
        create_action = menu.addAction("Создать генерацию от этого узла")
        references_action = menu.addAction("Показать референсы")
        add_result_action = menu.addAction("Добавить результат в референсы")
        add_result_action.setEnabled(bool(node["image_path"]))
        menu.addSeparator()
        delete_action = menu.addAction("Удалить ветку")
        action = menu.exec(self.history_tree.viewport().mapToGlobal(position))
        if action == create_action:
            self._create_child_draft(generation_id)
        elif action == references_action:
            self._show_node_references(generation_id)
        elif action == add_result_action:
            self._add_selected_result_as_reference()
        elif action == delete_action:
            self._delete_generation_subtree(generation_id)

    def _create_child_draft(self, parent_id: int) -> None:
        """Создать пустой черновик-потомок и открыть его в форме."""
        if self.history is None:
            return
        try:
            parent = self.history.get_node(parent_id)
        except sqlite3.Error as exc:
            self._log(f"Не удалось прочитать родительскую генерацию: {exc}")
            QMessageBox.critical(self, "Ошибка истории", str(exc))
            return
        if parent is None:
            return
        try:
            self._clear_reference_list_without_persistence()
            generation_id = self.history.create_draft(
                parent_id,
                str(parent["prompt"]),
                str(parent["negative_prompt"]),
                str(parent["model"]),
                str(parent["aspect_ratio"]),
                [],
            )
            self._refresh_tree(generation_id)
        except (sqlite3.Error, OSError, ValueError) as exc:
            self._log(f"Не удалось создать дочерний черновик: {exc}")
            QMessageBox.critical(self, "Ошибка истории", str(exc))

    def _add_selected_result_as_reference(self) -> None:
        """Добавить результат узла в активный черновик или создать потомка."""
        if self.history is None or self.selected_generation_id is None:
            return
        try:
            node = self.history.get_node(self.selected_generation_id)
            if node is None or not node["image_path"]:
                return
            result_path = Path(node["image_path"])
            image_bytes = result_path.read_bytes()
            target_id = self.active_draft_id
            if target_id is None:
                target_id = self.history.create_draft(
                    int(node["id"]),
                    str(node["prompt"]),
                    str(node["negative_prompt"]),
                    str(node["model"]),
                    str(node["aspect_ratio"]),
                    [],
                )
                self._refresh_tree(target_id)
            self.history.add_reference(target_id, image_bytes, result_path.name)
            self.active_draft_id = target_id
            self._load_draft_references(target_id)
            self._log(f"Результат добавлен в референсы черновика ID {target_id}.")
        except (sqlite3.Error, OSError, ValueError) as exc:
            self._log(f"Не удалось добавить результат в референсы: {exc}")
            QMessageBox.critical(self, "Ошибка референса", str(exc))

    def _show_node_references(self, generation_id: int) -> None:
        """Показать миниатюры и имена референсов узла."""
        if self.history is None:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(f"Референсы генерации ID {generation_id}")
        dialog.resize(480, 360)
        layout = QVBoxLayout(dialog)
        listing = QListWidget()
        listing.setViewMode(QListWidget.ViewMode.IconMode)
        listing.setIconSize(QSize(96, 96))
        try:
            references = self.history.get_references(generation_id)
            for reference in references:
                path = Path(reference["file_path"])
                name = reference["original_name"] or path.name
                item = QListWidgetItem(str(name))
                try:
                    item.setIcon(QIcon(create_thumbnail(path.read_bytes(), 96)))
                except (OSError, ValueError) as exc:
                    self._log(f"Не удалось показать референс {path.name}: {exc}")
                listing.addItem(item)
        except sqlite3.Error as exc:
            self._log(f"Не удалось получить референсы генерации: {exc}")
            QMessageBox.critical(self, "Ошибка истории", str(exc))
            return
        layout.addWidget(listing)
        close_button = QPushButton("Закрыть")
        close_button.clicked.connect(dialog.accept)
        layout.addWidget(close_button)
        dialog.exec()

    def _delete_generation_subtree(self, generation_id: int) -> None:
        """Подтвердить удаление ветки и синхронизировать дерево/предпросмотр."""
        if self.history is None:
            return
        answer = QMessageBox.question(
            self,
            "Удалить ветку",
            f"Удалить генерацию ID {generation_id} и всех её потомков?",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        selected_id = self.selected_generation_id
        try:
            selection_deleted = (
                selected_id is not None
                and self._is_in_subtree(selected_id, generation_id)
            )
            active_draft_deleted = (
                self.active_draft_id is not None
                and self._is_in_subtree(self.active_draft_id, generation_id)
            )
            self.history.delete_subtree(generation_id)
            if selection_deleted:
                self.selected_generation_id = None
                self.current_image_path = None
                self.preview.clear("Результат появится здесь")
                self._set_image_actions_enabled(False)
                self.add_result_reference_button.setEnabled(False)
            if selection_deleted or active_draft_deleted:
                self.active_draft_id = None
                self._clear_reference_list_without_persistence()
            self._refresh_tree(None if selection_deleted else selected_id)
        except (sqlite3.Error, OSError, ValueError) as exc:
            self._log(f"Не удалось удалить ветку: {exc}")
            QMessageBox.critical(self, "Ошибка удаления", str(exc))

    def _is_in_subtree(self, generation_id: int, ancestor_id: int) -> bool:
        if self.history is None:
            return False
        current = self.history.get_node(generation_id)
        while current is not None:
            if int(current["id"]) == ancestor_id:
                return True
            parent_id = current["parent_id"]
            current = self.history.get_node(int(parent_id)) if parent_id else None
        return False

    def _set_current_image(self, image_path: Path) -> None:
        self.current_image_path = image_path
        self.preview.set_image(image_path)
        enabled = not self.preview.source_pixmap.isNull()
        self._set_image_actions_enabled(enabled)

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
