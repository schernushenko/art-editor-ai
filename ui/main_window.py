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
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QCompleter,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGroupBox,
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
    QScrollArea,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QStyle,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.api_client import KodikClient, KodikVideoClient
from core.models import (
    GenerationConfig,
    ModelInfo,
    ReferenceImage,
)
from core.history_repo import HistoryRepository
from core.storage import AppStorage
from utils.images import create_thumbnail, file_to_data_uri
from workers.generation_worker import (
    CatalogFetchWorker,
    GenerationWorker,
    ResumeVideoJobsWorker,
    VideoGenerationWorker,
)


MODEL_LIMITS = {
    "black-forest-labs/flux-3-image": 10,
    "qwen/qwen-image-3-pro": 3,
}
VIDEO_MODEL_CAPABILITIES = {
    "black-forest-labs/flux-3-1-video": {
        "label": "Black Forest Labs: FLUX 3.1 Video",
        "durations": list(range(5, 21)),
        "resolutions": ["720p", "1080p", "2K", "4K"],
        "aspect_ratios": ["21:9", "16:9", "4:3", "1:1", "3:4", "9:16", "2:1", "9:21"],
        "generate_audio": True,
        "negative_prompt": False,
    },
    "x-ai/grok-imagine-video": {
        "label": "SpaceXSI: Grok Imagine Video",
        "durations": list(range(1, 16)),
        "resolutions": ["480p", "720p"],
        "aspect_ratios": [
            "16:9", "9:16", "1:1", "4:3", "3:4", "3:2", "2:3", "21:9", "5:2"
        ],
        "generate_audio": True,
        "negative_prompt": False,
    },
    "x-ai/grok-imagine-video-1.5": {
        "label": "SpaceXSI: Grok Imagine Video 1.5",
        "durations": list(range(1, 16)),
        "resolutions": ["480p", "720p", "1080p"],
        "aspect_ratios": [
            "16:9", "9:16", "1:1", "4:3", "3:4", "3:2", "2:3", "21:9", "5:2"
        ],
        "generate_audio": True,
        "negative_prompt": False,
    },
    "bytedance/seedance-2.5": {
        "label": "ByteDance: Seedance 2.5",
        "durations": list(range(4, 31)),
        "resolutions": ["480p", "720p", "1080p"],
        "aspect_ratios": ["16:9", "4:3", "1:1", "3:4", "9:16", "21:9"],
        "generate_audio": True,
        "negative_prompt": False,
    },
}
VIDEO_REFERENCE_LIMIT = 8
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
AUDIO_EXTENSIONS = {".mp3", ".wav", ".ogg"}
VIDEO_EXTENSIONS = {".mp4"}
DEFAULT_BASE_URL = "https://api.kodikrouter.ru/v1"
REFERENCE_FILTER = (
    "Media (*.png *.jpg *.jpeg *.webp *.mp3 *.wav *.ogg *.mp4)"
)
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


class FullscreenReferenceDialog(QDialog):
    """Полноэкранный просмотр изображения, видео или аудиореференса."""

    def __init__(
        self, path: Path, kind: str, media_url: str, parent: QWidget | None = None
    ) -> None:
        """Создать полноэкранный просмотр выбранного локального медиафайла."""
        super().__init__(parent)
        self.setWindowTitle(path.name)
        self.setStyleSheet("QDialog { background: #101114; color: #eeeeee; }")
        layout = QVBoxLayout(self)
        self.stack = QStackedWidget()

        self.image_label = QLabel()
        self.image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image_label.setStyleSheet("QLabel { background: #101114; }")
        self.source_pixmap = QPixmap(str(path)) if kind == "image" else QPixmap()
        if self.source_pixmap.isNull() and kind == "image":
            self.image_label.setText("Не удалось открыть изображение")
        self.stack.addWidget(self.image_label)

        video_page = QWidget()
        video_layout = QVBoxLayout(video_page)
        self.video_widget = QVideoWidget()
        self.media_status = QLabel(path.name)
        self.media_status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.play_button = QPushButton("Воспроизвести")
        self.play_button.clicked.connect(self._toggle_playback)
        video_layout.addWidget(self.video_widget, 1)
        video_layout.addWidget(self.media_status)
        video_layout.addWidget(self.play_button)
        self.stack.addWidget(video_page)

        self.audio_output = QAudioOutput(self)
        self.player = QMediaPlayer(self)
        self.player.setAudioOutput(self.audio_output)
        self.player.setVideoOutput(self.video_widget)
        self.player.playbackStateChanged.connect(self._on_playback_state_changed)
        self.player.errorOccurred.connect(self._on_playback_error)
        if kind == "image":
            self.stack.setCurrentIndex(0)
        elif kind in {"audio", "video"}:
            self.player.setSource(QUrl(media_url))
            self.stack.setCurrentIndex(1)
            self.media_status.setText(
                f"{'Аудио' if kind == 'audio' else 'Видео'}: {path.name}"
            )
        else:
            self.media_status.setText("Неподдерживаемый тип медиа")
            self.play_button.setEnabled(False)
            self.stack.setCurrentIndex(1)

        close_button = QPushButton("Закрыть (Esc)")
        close_button.clicked.connect(self.close)
        layout.addWidget(self.stack, 1)
        layout.addWidget(close_button)
        self._scale_image()

    def resizeEvent(self, event) -> None:
        """Подогнать полноразмерное изображение к текущему окну."""
        super().resizeEvent(event)
        self._scale_image()

    def closeEvent(self, event) -> None:
        """Остановить локальное воспроизведение при закрытии просмотра."""
        self.player.stop()
        self.player.setSource(QUrl())
        super().closeEvent(event)

    def _scale_image(self) -> None:
        """Масштабировать изображение с сохранением пропорций."""
        if not self.source_pixmap.isNull():
            self.image_label.setPixmap(
                self.source_pixmap.scaled(
                    self.stack.size(),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )

    def _toggle_playback(self) -> None:
        """Переключить воспроизведение аудио или видео."""
        if self.player.isPlaying():
            self.player.pause()
        else:
            self.player.play()

    def _on_playback_state_changed(
        self, state: QMediaPlayer.PlaybackState
    ) -> None:
        """Обновить подпись кнопки по состоянию медиаплеера."""
        label = "Пауза" if state == QMediaPlayer.PlaybackState.PlayingState else "Воспроизвести"
        self.play_button.setText(label)

    def _on_playback_error(
        self, error: QMediaPlayer.Error, error_string: str
    ) -> None:
        """Показать сообщение при ошибке открытия медиафайла."""
        self.media_status.setText(
            f"Не удалось воспроизвести: {error_string or error}"
        )
        self.play_button.setEnabled(False)


class ReferencePanel(QWidget):
    """Левая секция со списком референсов выбранного узла."""

    def __init__(
        self,
        on_files_dropped: Callable[[list[str]], None],
        on_add: Callable[[], None],
        on_remove: Callable[[], None],
        on_clear: Callable[[], None],
        parent: QWidget | None = None,
    ) -> None:
        """Создать список референсов и управляющие кнопки."""
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(QLabel("Референсы узла"))

        self.reference_list = ReferenceListWidget(on_files_dropped)
        self.reference_list.setMinimumHeight(115)
        self.reference_list.setMaximumHeight(175)
        layout.addWidget(self.reference_list)

        self.empty_label = QLabel("Нет референсов")
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.empty_label)

        buttons = QHBoxLayout()
        add_button = QPushButton("Добавить медиафайлы")
        add_button.clicked.connect(on_add)
        remove_button = QPushButton("Удалить выбранный")
        remove_button.clicked.connect(on_remove)
        clear_button = QPushButton("Очистить все")
        clear_button.clicked.connect(on_clear)
        buttons.addWidget(add_button)
        buttons.addWidget(remove_button)
        buttons.addWidget(clear_button)
        layout.addLayout(buttons)

        self.reference_count_label = QLabel()
        layout.addWidget(self.reference_count_label)

    def update_empty_state(self) -> None:
        """Показывать подпись только при пустом списке."""
        self.empty_label.setVisible(self.reference_list.count() == 0)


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
        self.worker: GenerationWorker | VideoGenerationWorker | None = None
        self._generation_timed_out = False
        self._generation_started_at: float | None = None
        self._previous_model_index = 0
        self._all_models: list[tuple[str, str]] = []
        self._last_valid_model_id: str | None = None
        self._model_ui_ready = False
        self.active_parameters: tuple[str, str, str, str] | None = None
        self.generation_type = "image"
        self.current_media_type = "image"
        self._video_job_id: str | None = None
        self._video_status = ""
        self._video_progress: int | None = None
        self.catalog_models: dict[str, list[ModelInfo]] = {
            "images": [],
            "videos": [],
        }
        self.catalog_worker: CatalogFetchWorker | None = None
        self.resume_worker: ResumeVideoJobsWorker | None = None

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
            self._start_resume_pending_videos()
        self._load_catalog_cache()
        self._start_catalog_fetch()

    def _build_ui(self) -> None:
        """Создать все элементы интерфейса и связать их с обработчиками."""
        root = QWidget()
        root_layout = QVBoxLayout(root)
        splitter = QSplitter(Qt.Orientation.Horizontal)

        left_panel = QWidget()
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(0, 0, 0, 0)
        connection_group = QGroupBox("Подключение")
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
        connection_group.setLayout(connection_form)
        left_layout.addWidget(connection_group)

        self.reference_panel = ReferencePanel(
            self._add_reference_files,
            self._choose_reference_files,
            self._remove_selected_reference,
            self._clear_references,
        )
        self.reference_list = self.reference_panel.reference_list
        self.reference_count_label = self.reference_panel.reference_count_label
        self.reference_list.setContextMenuPolicy(
            Qt.ContextMenuPolicy.CustomContextMenu
        )
        self.reference_list.customContextMenuRequested.connect(
            self._show_reference_context_menu
        )
        left_layout.addWidget(self.reference_panel)

        generation_group = QGroupBox("Параметры генерации")
        generation_layout = QVBoxLayout(generation_group)
        self.generation_type_combo = QComboBox()
        self.generation_type_combo.addItem("Изображение", "image")
        self.generation_type_combo.addItem("Видео", "video")
        self.generation_type_combo.currentIndexChanged.connect(
            self._on_generation_type_changed
        )
        self.model_combo = QComboBox()
        self.model_combo.setEditable(True)
        self.model_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        completer = self.model_combo.completer()
        completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer.activated[str].connect(self._on_model_completion_activated)
        self._populate_model_combo("image")
        # При открытии списка показываются совпадения текущего фильтра.
        self.model_combo.lineEdit().textEdited.connect(self._apply_model_filter)
        self.model_combo.lineEdit().returnPressed.connect(
            self._accept_first_filtered_model
        )
        self.model_combo.lineEdit().editingFinished.connect(
            self._restore_model_selection
        )
        self.model_combo.activated.connect(self._on_model_activated)
        self.aspect_combo = QComboBox()
        self.aspect_combo.addItems(["4:3", "16:9", "1:1", "3:2"])
        options_form = QFormLayout()
        options_form.addRow("Тип:", self.generation_type_combo)
        options_form.addRow("Модель:", self.model_combo)
        options_form.addRow("Соотношение сторон:", self.aspect_combo)
        self.refresh_catalog_button = QPushButton("Обновить каталог моделей")
        self.refresh_catalog_button.clicked.connect(self._start_catalog_fetch)
        options_form.addRow("", self.refresh_catalog_button)
        self.video_duration = QSpinBox()
        self.video_duration.setRange(1, 45)
        self.video_duration.setValue(5)
        self.video_resolution_combo = QComboBox()
        self.video_resolution_combo.addItems(["720p", "1080p"])
        self.generate_audio_checkbox = QCheckBox("Генерировать аудио")
        self.audio_reference_type_combo = QComboBox()
        self.audio_reference_type_combo.addItem("audio_url", "audio_url")
        self.audio_reference_type_combo.addItem("audio", "audio")
        options_form.addRow("Длительность (сек):", self.video_duration)
        options_form.addRow("Разрешение:", self.video_resolution_combo)
        options_form.addRow("", self.generate_audio_checkbox)
        options_form.addRow("Формат audio ref:", self.audio_reference_type_combo)
        self.video_parameter_widgets = [
            self.video_duration,
            self.video_resolution_combo,
            self.generate_audio_checkbox,
            self.audio_reference_type_combo,
        ]
        self.video_parameter_labels = [
            options_form.labelForField(widget) for widget in self.video_parameter_widgets
        ]
        for widget, label in zip(
            self.video_parameter_widgets, self.video_parameter_labels
        ):
            widget.hide()
            if label is not None:
                label.hide()
        generation_layout.addLayout(options_form)
        self.model_combo.currentIndexChanged.connect(self._on_model_changed)
        self.aspect_combo.currentTextChanged.connect(
            lambda value: self.storage.set_setting("aspect_ratio", value)
        )

        generation_layout.addWidget(QLabel("Промпт:"))
        self.prompt_edit = QPlainTextEdit()
        self.prompt_edit.setPlaceholderText(
            "Опишите, что нужно сделать с референсами..."
        )
        self.prompt_edit.setMinimumHeight(110)
        generation_layout.addWidget(self.prompt_edit)
        self.negative_prompt_label = QLabel("Negative prompt (необязательно):")
        generation_layout.addWidget(self.negative_prompt_label)
        self.negative_prompt_edit = QLineEdit()
        generation_layout.addWidget(self.negative_prompt_edit)

        self.generate_button = QPushButton("Сгенерировать")
        self.generate_button.clicked.connect(self._start_generation)
        self.generate_button.setMinimumHeight(36)
        self.reset_generation_button = QPushButton(
            "Сбросить ожидание и разрешить повтор"
        )
        self.reset_generation_button.clicked.connect(
            self._reset_generation_lock
        )
        self.reset_generation_button.hide()
        left_layout.addWidget(generation_group)

        left_scroll = QScrollArea()
        left_scroll.setWidgetResizable(True)
        left_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        left_scroll.setWidget(left_panel)
        left_column = QWidget()
        left_column_layout = QVBoxLayout(left_column)
        left_column_layout.setContentsMargins(0, 0, 0, 0)
        left_column_layout.addWidget(left_scroll, 1)
        left_column_layout.addWidget(self.generate_button)
        left_column_layout.addWidget(self.reset_generation_button)

        right_panel = QWidget()
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_splitter = QSplitter(Qt.Orientation.Vertical)

        result_panel = QWidget()
        result_layout = QVBoxLayout(result_panel)
        result_layout.addWidget(QLabel("Результат"))
        self.preview = PreviewLabel()
        self.video_widget = QVideoWidget()
        self.video_audio_output = QAudioOutput(self)
        self.video_player = QMediaPlayer(self)
        self.video_player.setAudioOutput(self.video_audio_output)
        self.video_player.setVideoOutput(self.video_widget)
        self.preview_stack = QStackedWidget()
        self.preview_stack.addWidget(self.preview)
        video_page = QWidget()
        video_layout = QVBoxLayout(video_page)
        video_layout.setContentsMargins(0, 0, 0, 0)
        video_layout.addWidget(self.video_widget, 1)
        video_controls = QHBoxLayout()
        self.video_play_button = QPushButton("Play")
        self.video_play_button.clicked.connect(self._play_result_video)
        self.video_pause_button = QPushButton("Pause")
        self.video_pause_button.clicked.connect(self.video_player.pause)
        self.video_stop_button = QPushButton("Stop")
        self.video_stop_button.clicked.connect(self.video_player.stop)
        for button in (
            self.video_play_button, self.video_pause_button, self.video_stop_button
        ):
            button.setEnabled(False)
            video_controls.addWidget(button)
        video_layout.addLayout(video_controls)
        self.preview_stack.addWidget(video_page)
        result_layout.addWidget(self.preview_stack, 1)
        action_row = QHBoxLayout()
        self.open_button = QPushButton("Открыть файл")
        self.open_button.clicked.connect(self._open_current_image)
        self.save_as_button = QPushButton("Сохранить как...")
        self.save_as_button.clicked.connect(self._save_current_image_as)
        self.copy_button = QPushButton("Копировать в буфер")
        self.copy_button.clicked.connect(self._copy_current_image)
        self.copy_button.setText("Копировать изображение")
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
        result_layout.addLayout(action_row)

        history_panel = QWidget()
        history_layout = QVBoxLayout(history_panel)
        history_layout.addWidget(QLabel("Дерево генераций"))
        self.history_tree = QTreeWidget()
        self.history_tree.setHeaderHidden(True)
        self.history_tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.history_tree.customContextMenuRequested.connect(
            self._show_history_context_menu
        )
        self.history_tree.itemExpanded.connect(self._load_tree_children)
        self.history_tree.currentItemChanged.connect(self._on_tree_selection_changed)
        history_layout.addWidget(self.history_tree, 1)

        right_splitter.addWidget(result_panel)
        right_splitter.addWidget(history_panel)
        right_splitter.setStretchFactor(0, 3)
        right_splitter.setStretchFactor(1, 2)
        right_layout.addWidget(right_splitter)

        splitter.addWidget(left_column)
        splitter.addWidget(right_panel)
        splitter.setStretchFactor(0, 35)
        splitter.setStretchFactor(1, 65)
        splitter.setSizes([410, 770])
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
        self._model_ui_ready = True

    def _load_settings(self) -> None:
        """Загрузить сохранённые значения настроек подключения и модели."""
        self.base_url_edit.setText(
            str(self.storage.get_setting("base_url", DEFAULT_BASE_URL))
        )
        generation_type = str(self.storage.get_setting("generation_type", "image"))
        type_index = self.generation_type_combo.findData(generation_type)
        if type_index >= 0:
            self.generation_type_combo.setCurrentIndex(type_index)
        model = str(
            self.storage.get_setting(
                "model", "black-forest-labs/flux-3-image"
            )
        )
        index = self.model_combo.findData(model)
        if index >= 0:
            self.model_combo.setCurrentIndex(index)
        self._set_model_line_edit_to_selection()
        self._on_model_changed(self.model_combo.currentIndex())
        aspect_ratio = str(self.storage.get_setting("aspect_ratio", "4:3"))
        aspect_index = self.aspect_combo.findText(aspect_ratio)
        if aspect_index >= 0:
            self.aspect_combo.setCurrentIndex(aspect_index)
        self.video_duration.setValue(
            int(self.storage.get_setting("video_duration", 5))
        )
        resolution = str(self.storage.get_setting("video_resolution", "720p"))
        resolution_index = self.video_resolution_combo.findText(resolution)
        if resolution_index >= 0:
            self.video_resolution_combo.setCurrentIndex(resolution_index)
        audio_reference_type = str(
            self.storage.get_setting("audio_reference_type", "audio_url")
        )
        audio_reference_index = self.audio_reference_type_combo.findData(
            audio_reference_type
        )
        if audio_reference_index >= 0:
            self.audio_reference_type_combo.setCurrentIndex(audio_reference_index)
        self.generate_audio_checkbox.setChecked(
            self.storage.get_setting("generate_audio", False) is True
            or str(self.storage.get_setting("generate_audio", "false")).lower()
            == "true"
        )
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

    def _load_catalog_cache(self) -> None:
        """Применить свежий кэш каталога до сетевого обновления."""
        cache = self.storage.load_catalog_cache(ttl_hours=24)
        if not cache:
            return
        surfaces = cache.get("surfaces", {})
        for surface in ("images", "videos"):
            entries = surfaces.get(surface, []) if isinstance(surfaces, dict) else []
            self.catalog_models[surface] = [
                ModelInfo.from_dict(entry)
                for entry in entries
                if isinstance(entry, dict) and entry.get("id")
            ]
        count = len(self.catalog_models["images"]) + len(self.catalog_models["videos"])
        self._log(
            f"Каталог моделей: источник кэш, {count} моделей; "
            f"обновление: {cache.get('fetched_at', 'неизвестно')}."
        )
        if hasattr(self, "model_combo"):
            self._populate_model_combo(self.generation_type)
            self._update_model_parameters()

    def _start_catalog_fetch(self) -> None:
        """Запустить сетевое обновление каталога вне GUI-потока."""
        if self.catalog_worker is not None and self.catalog_worker.isRunning():
            return
        config = GenerationConfig(
            base_url=self.base_url_edit.text().strip() or DEFAULT_BASE_URL,
            api_key=self.api_key_edit.text().strip(),
        )
        self.catalog_worker = CatalogFetchWorker(
            config,
            request_logger=self.storage.append_api_log,
        )
        self.catalog_worker.log_message.connect(self._log)
        self.catalog_worker.fetched.connect(self._on_catalog_fetched)
        self.catalog_worker.finished.connect(self._catalog_fetch_finished)
        if hasattr(self, "refresh_catalog_button"):
            self.refresh_catalog_button.setEnabled(False)
        self._log("Каталог моделей: запускается сетевое обновление.")
        self.catalog_worker.start()

    def _on_catalog_fetched(self, data: dict[str, Any]) -> None:
        """Сохранить и применить актуальный каталог моделей."""
        surfaces = data.get("surfaces", {})
        for surface in ("images", "videos"):
            entries = surfaces.get(surface, []) if isinstance(surfaces, dict) else []
            self.catalog_models[surface] = [
                ModelInfo.from_dict(entry)
                for entry in entries
                if isinstance(entry, dict) and entry.get("id")
            ]
        count = len(self.catalog_models["images"]) + len(self.catalog_models["videos"])
        if count:
            try:
                self.storage.save_catalog_cache(data)
                source = "сеть"
            except OSError as exc:
                source = "сеть"
                self._log(f"Не удалось сохранить кэш каталога: {exc}")
        else:
            source = "fallback"
        self._log(f"Каталог моделей: источник {source}, всего моделей: {count}.")
        if count:
            selected = str(self.model_combo.currentData() or "")
            self._populate_model_combo(self.generation_type)
            if selected and self.model_combo.findData(selected) >= 0:
                self.model_combo.setCurrentIndex(self.model_combo.findData(selected))
            else:
                if selected:
                    self._log(
                        f"Сохранённая модель недоступна для типа "
                        f"{self.generation_type}: {selected}; выбрана первая доступная."
                    )
            self._update_model_parameters()

    def _catalog_fetch_finished(self) -> None:
        if hasattr(self, "refresh_catalog_button"):
            self.refresh_catalog_button.setEnabled(True)
        self.catalog_worker = None

    def _start_resume_pending_videos(self) -> None:
        """Восстановить до трёх незавершённых video job при старте."""
        if self.history is None:
            return
        try:
            jobs = self.history.list_pending_video_jobs()
        except sqlite3.Error as exc:
            self._log(f"Не удалось получить незавершённые видео-задачи: {exc}")
            return
        if not jobs:
            return
        config = GenerationConfig(
            base_url=self.base_url_edit.text().strip() or DEFAULT_BASE_URL,
            api_key=self.api_key_edit.text().strip(),
        )
        self.resume_worker = ResumeVideoJobsWorker(
            lambda cfg: KodikVideoClient(
                cfg,
                request_logger=self.storage.append_api_log,
            ),
            config,
            jobs,
            self.storage.save_video,
            self._log,
        )
        self.resume_worker.job_updated.connect(self._on_resume_job_updated)
        self.resume_worker.log_message.connect(self._log)
        self.resume_worker.finished_all.connect(self._resume_finished)
        self._log(
            f"Восстановление незавершённых видео-задач: найдено {len(jobs)}, "
            f"запущено до {min(3, len(jobs))}."
        )
        self.resume_worker.start()

    def _on_resume_job_updated(self, data: dict[str, Any]) -> None:
        """Применить результат восстановления задачи к БД и UI."""
        generation_id = int(data["generation_id"])
        status = str(data["status"])
        progress = data.get("progress")
        error = data.get("error")
        if self.history is None:
            return
        try:
            if status == "completed":
                result_path = data.get("result_path")
                if not result_path:
                    return
                self.history.update_result(
                    generation_id,
                    b"",
                    media_type="video",
                    duration=data.get("duration"),
                    resolution=data.get("resolution"),
                    result_path=Path(str(result_path)),
                )
                self.history.finish_video_job(generation_id, "completed", 100, None)
                self.history.clear_video_job(generation_id)
                self._refresh_tree(generation_id)
                if self.selected_generation_id == generation_id:
                    self._display_media(Path(str(result_path)), "video")
                    self.add_result_reference_button.setEnabled(True)
            elif status == "failed":
                self.history.update_video_job(
                    generation_id, "failed", progress, str(error or "")
                )
                self._refresh_tree(generation_id)
            else:
                self.history.update_video_job(
                    generation_id, status, progress, None
                )
                self._update_tree_item_status(generation_id, status, progress)
            self._log(
                f"Восстановление video job: generation={generation_id}, "
                f"job_id={data.get('job_id') or '-'}, status={status}, "
                f"progress={progress if progress is not None else '-'}, error={error or '-'}."
            )
        except (sqlite3.Error, OSError, ValueError) as exc:
            self._log(f"Не удалось применить восстановление видео: {exc}")

    def _resume_finished(self) -> None:
        self.resume_worker = None

    def _toggle_api_key_visibility(self) -> None:
        visible = self.api_key_edit.echoMode() == QLineEdit.EchoMode.Password
        self.api_key_edit.setEchoMode(
            QLineEdit.EchoMode.Normal if visible else QLineEdit.EchoMode.Password
        )
        self.toggle_key_button.setText("Скрыть" if visible else "Показать")

    def _on_model_changed(self, index: int) -> None:
        if not hasattr(self, "model_combo") or index < 0:
            return
        new_model = self.model_combo.itemData(index)
        if not isinstance(new_model, str) or not new_model:
            return
        limit = self._reference_limit()
        if len(self.references) > limit:
            QMessageBox.warning(
                self,
                "Слишком много референсов",
                f"Для текущего режима доступно не более {limit} референсов. "
                "Удалите лишние изображения перед сменой модели.",
            )
            self._restore_previous_valid_model()
            return
        self._previous_model_index = index
        self._last_valid_model_id = new_model
        self.storage.set_setting("model", new_model)
        self._update_model_parameters()
        self._update_reference_count()

    def _populate_model_combo(self, generation_type: str) -> None:
        """Подготовить полный список моделей для выбранного типа генерации."""
        self._all_models = []
        model_infos = self.catalog_models.get(
            "videos" if generation_type == "video" else "images",
            [],
        )
        if model_infos:
            for model in model_infos:
                if generation_type == "video":
                    capabilities = VIDEO_MODEL_CAPABILITIES.get(model.id, {})
                    label = str(capabilities.get("label") or model.id)
                else:
                    label = model.id
                self._all_models.append((label, model.id))
        elif generation_type == "video":
            for model_id, capabilities in VIDEO_MODEL_CAPABILITIES.items():
                self._all_models.append((capabilities["label"], model_id))
        else:
            for model_id in MODEL_LIMITS:
                self._all_models.append((model_id, model_id))
        self._apply_model_filter("")
        self._set_model_line_edit_to_selection()

    def _apply_model_filter(self, text: str) -> None:
        """Отфильтровать список моделей, сохраняя выбор только из каталога."""
        query = text.strip().lower()
        previous_model = self.model_combo.currentData()
        if not isinstance(previous_model, str) or not previous_model:
            previous_model = self._last_valid_model_id
        if not previous_model:
            saved_model = self.storage.get_setting("model", "")
            previous_model = str(saved_model) if saved_model else None
        filtered = [
            (label, model_id)
            for label, model_id in self._all_models
            if not query
            or query in label.lower()
            or query in model_id.lower()
        ]
        filtered_ids = {model_id for _, model_id in filtered}
        selected_model = (
            previous_model
            if isinstance(previous_model, str) and previous_model in filtered_ids
            else (filtered[0][1] if filtered else None)
        )

        was_blocked = self.model_combo.blockSignals(True)
        self.model_combo.clear()
        for label, model_id in filtered:
            self.model_combo.addItem(label, model_id)
        if filtered:
            selected_index = self.model_combo.findData(selected_model)
            self.model_combo.setCurrentIndex(max(0, selected_index))
        else:
            self.model_combo.addItem("Нет подходящих моделей", None)
            self.model_combo.setItemData(
                0, Qt.ItemFlag.NoItemFlags, Qt.ItemDataRole.UserRole - 1
            )
        self.model_combo.lineEdit().setText(text)
        self.model_combo.blockSignals(was_blocked)

        if filtered:
            self._previous_model_index = self.model_combo.currentIndex()
        if filtered and selected_model != previous_model:
            if self._model_ui_ready:
                self._on_model_changed(self.model_combo.currentIndex())
            else:
                self._last_valid_model_id = selected_model

    def _set_model_line_edit_to_selection(self) -> None:
        """Показывать label выбранной модели, а не произвольный ввод."""
        index = self.model_combo.currentIndex()
        if index < 0 or self.model_combo.itemData(index) is None:
            return
        line_edit = self.model_combo.lineEdit()
        was_blocked = line_edit.blockSignals(True)
        line_edit.setText(self.model_combo.itemText(index))
        line_edit.blockSignals(was_blocked)

    def _restore_previous_valid_model(self) -> None:
        """Вернуть последнюю валидную модель и полный список."""
        was_blocked = self.model_combo.blockSignals(True)
        self.model_combo.clear()
        for label, model_id in self._all_models:
            self.model_combo.addItem(label, model_id)
        index = self.model_combo.findData(self._last_valid_model_id)
        if index < 0 and self.model_combo.count():
            index = 0
        self.model_combo.setCurrentIndex(index)
        self.model_combo.blockSignals(was_blocked)
        self._previous_model_index = max(index, 0)
        if index >= 0:
            self._last_valid_model_id = str(self.model_combo.itemData(index))
        self._set_model_line_edit_to_selection()

    def _restore_model_selection(self) -> None:
        """При потере фокуса отменить произвольный текст фильтра."""
        current_model = self.model_combo.currentData()
        if not isinstance(current_model, str) or not current_model:
            current_model = self._last_valid_model_id
        if current_model:
            self._last_valid_model_id = current_model
        self._apply_model_filter("")
        self._set_model_line_edit_to_selection()

    def _accept_first_filtered_model(self) -> None:
        """По Enter выбрать первую модель, совпавшую с поисковым текстом."""
        query = self.model_combo.lineEdit().text().strip().lower()
        matching = next(
            (
                model_id for label, model_id in self._all_models
                if not query
                or query in label.lower()
                or query in model_id.lower()
            ),
            None,
        )
        if matching is None:
            self._restore_model_selection()
            return
        index = self.model_combo.findData(matching)
        if index < 0:
            self._apply_model_filter(query)
            index = self.model_combo.findData(matching)
        if index >= 0:
            self.model_combo.setCurrentIndex(index)
            self._on_model_activated(index)

    def _on_model_activated(self, index: int) -> None:
        """После выбора из списка сбросить фильтр и показать полный список."""
        model_id = self.model_combo.itemData(index)
        if not isinstance(model_id, str) or not model_id:
            self._restore_model_selection()
            return
        self._last_valid_model_id = model_id
        self._apply_model_filter("")
        self._set_model_line_edit_to_selection()

    def _on_model_completion_activated(self, label: str) -> None:
        """Принять completer-результат только если он есть в текущем списке."""
        index = self.model_combo.findText(label)
        if index >= 0 and isinstance(self.model_combo.itemData(index), str):
            self.model_combo.setCurrentIndex(index)
            self._on_model_activated(index)

    def _on_generation_type_changed(self, index: int) -> None:
        """Переключить набор моделей и параметров между image и video."""
        if not hasattr(self, "model_combo"):
            return
        generation_type = str(self.generation_type_combo.itemData(index))
        if generation_type == self.generation_type:
            return
        self.generation_type = generation_type
        line_edit = self.model_combo.lineEdit()
        was_blocked = line_edit.blockSignals(True)
        line_edit.clear()
        line_edit.blockSignals(was_blocked)
        self._populate_model_combo(generation_type)
        for widget, label in zip(
            self.video_parameter_widgets, self.video_parameter_labels
        ):
            if label is not None:
                label.setVisible(generation_type == "video")
            widget.setVisible(generation_type == "video")
        self.storage.set_setting("generation_type", generation_type)
        selected_model = self.model_combo.currentData()
        if isinstance(selected_model, str):
            self.storage.set_setting("model", selected_model)
        self._update_model_parameters()
        self._update_reference_count()

    def _update_model_parameters(self) -> None:
        """Подстроить поля формы под параметры выбранной модели."""
        if self.generation_type == "image":
            aspect_ratio = self.aspect_combo.currentText()
            self.aspect_combo.clear()
            self.aspect_combo.addItems(["4:3", "16:9", "1:1", "3:2"])
            aspect_index = self.aspect_combo.findText(aspect_ratio)
            self.aspect_combo.setCurrentIndex(
                aspect_index if aspect_index >= 0 else 0
            )
            self.negative_prompt_label.show()
            self.negative_prompt_edit.show()
            return
        capabilities = VIDEO_MODEL_CAPABILITIES.get(self.model_combo.currentData())
        if capabilities is None:
            capabilities = {
                "durations": list(range(1, 46)),
                "resolutions": ["480p", "720p", "1080p", "2K", "4K"],
                "aspect_ratios": ["16:9", "9:16", "1:1", "4:3"],
                "generate_audio": True,
                "negative_prompt": False,
            }
        model_infos = self.catalog_models.get("videos", [])
        model_info = next(
            (item for item in model_infos if item.id == self.model_combo.currentData()),
            None,
        )
        duration_supported = (
            model_info is None
            or "duration" in model_info.supported_parameters
            or "durations" in model_info.supported_parameters
        )
        resolution_supported = (
            model_info is None
            or "resolution" in model_info.supported_parameters
            or "resolutions" in model_info.supported_parameters
        )
        self.video_duration.setVisible(duration_supported)
        duration_label = self.video_parameter_labels[0]
        if duration_label is not None:
            duration_label.setVisible(duration_supported)
        self.video_duration.setRange(
            int(capabilities["durations"][0]),
            int(capabilities["durations"][-1]),
        )
        resolution = str(self.video_resolution_combo.currentText())
        resolutions = capabilities["resolutions"]
        if not resolution_supported:
            resolutions = ["720p"]
        self.video_resolution_combo.clear()
        self.video_resolution_combo.addItems(resolutions)
        resolution_index = self.video_resolution_combo.findText(resolution)
        self.video_resolution_combo.setCurrentIndex(
            resolution_index if resolution_index >= 0 else 0
        )
        aspect_ratio = self.aspect_combo.currentText()
        self.aspect_combo.clear()
        self.aspect_combo.addItems(capabilities["aspect_ratios"])
        aspect_index = self.aspect_combo.findText(aspect_ratio)
        self.aspect_combo.setCurrentIndex(aspect_index if aspect_index >= 0 else 0)
        audio_supported = bool(capabilities["generate_audio"])
        if model_info is not None:
            params = model_info.supported_parameters
            audio_supported = (
                "generate_audio" in params or "audio" in params
            ) if params else audio_supported
        self.generate_audio_checkbox.setEnabled(audio_supported)
        if not audio_supported:
            self.generate_audio_checkbox.setChecked(False)
        negative_supported = bool(capabilities["negative_prompt"])
        if model_info is not None:
            params = model_info.supported_parameters
            negative_supported = "negative_prompt" in params if params else negative_supported
        self.negative_prompt_label.setVisible(negative_supported)
        self.negative_prompt_edit.setVisible(negative_supported)

    def _reference_limit(self) -> int:
        if self.generation_type == "video":
            model_info = next(
                (
                    item for item in self.catalog_models.get("videos", [])
                    if item.id == self.model_combo.currentData()
                ),
                None,
            )
            return (
                model_info.max_references
                if model_info and model_info.max_references is not None
                else VIDEO_REFERENCE_LIMIT
            )
        model_info = next(
            (
                item for item in self.catalog_models.get("images", [])
                if item.id == self.model_combo.currentData()
            ),
            None,
        )
        if model_info and model_info.max_references is not None:
            return model_info.max_references
        return MODEL_LIMITS.get(self.model_combo.currentData(), 10)

    def _choose_reference_files(self) -> None:
        last_dir = str(self.storage.get_setting("last_reference_dir", ""))
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Выберите медиафайлы", last_dir, REFERENCE_FILTER
        )
        if paths:
            self._add_reference_files(paths)

    def _show_reference_context_menu(self, position: QPoint) -> None:
        """Открыть контекстное меню выбранного референса."""
        item = self.reference_list.itemAt(position)
        if item is None:
            return
        self.reference_list.setCurrentItem(item)
        action = QMenu(self.reference_list)
        view_action = action.addAction("Открыть на весь экран")
        selected = action.exec(self.reference_list.viewport().mapToGlobal(position))
        if selected != view_action:
            return
        index = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(index, int) or not 0 <= index < len(self.references):
            return
        reference = self.references[index]
        if not reference.path.is_file():
            QMessageBox.warning(
                self,
                "Файл не найден",
                f"Не удалось найти референс:\n{reference.path}",
            )
            return
        self._stop_video_player()
        dialog = FullscreenReferenceDialog(
            reference.path,
            reference.kind,
            self.storage.get_media_url(reference.path),
            self,
        )
        dialog.showFullScreen()
        dialog.exec()

    def _add_reference_files(self, paths: list[str]) -> None:
        limit = self._reference_limit()
        accepted = 0
        last_accepted_dir = ""
        owner_id = (
            self.active_draft_id
            if self.active_draft_id is not None
            else self.selected_generation_id
        )
        if owner_id is not None and self.history is None:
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
            suffix = image_path.suffix.lower()
            if suffix in IMAGE_EXTENSIONS:
                kind = "image"
            elif suffix in AUDIO_EXTENSIONS:
                kind = "audio"
            elif suffix in VIDEO_EXTENSIONS:
                kind = "video"
            else:
                self._log(f"Пропущен неподдерживаемый формат: {image_path.name}")
                continue
            if self.generation_type == "image" and kind != "image":
                self._log(f"Для генерации изображений подходит только image: {image_path.name}")
                continue
            try:
                data_uri = file_to_data_uri(image_path)
                raw_data = image_path.read_bytes()
                mime_type = data_uri.split(";", 1)[0][5:]
                thumbnail = create_thumbnail(raw_data) if kind == "image" else None
            except (OSError, ValueError) as exc:
                QMessageBox.warning(
                    self, "Не удалось загрузить изображение", f"{image_path.name}: {exc}"
                )
                continue
            reference = ReferenceImage(
                image_path, data_uri, kind=kind, mime_type=mime_type
            )
            if owner_id is not None and self.history is not None:
                try:
                    self.history.add_reference(
                        owner_id,
                        raw_data,
                        image_path.name,
                        kind=kind,
                        mime_type=mime_type,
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
                    f"{image_path.name}\n{kind} | {len(raw_data) / 1024:.1f} KB"
                )
                if thumbnail is not None:
                    item.setIcon(QIcon(thumbnail))
                else:
                    icon = (
                        QStyle.StandardPixmap.SP_MediaVolume
                        if kind == "audio"
                        else QStyle.StandardPixmap.SP_MediaPlay
                    )
                    item.setIcon(QApplication.style().standardIcon(icon))
                item.setData(Qt.ItemDataRole.UserRole, len(self.references) - 1)
                self.reference_list.addItem(item)
            accepted += 1
            last_accepted_dir = str(image_path.parent)
        if owner_id is not None and accepted:
            self._load_node_references(owner_id)
        if accepted:
            self.storage.set_setting(
                "last_reference_dir", last_accepted_dir
            )
        self._update_reference_count()
        self.reference_panel.update_empty_state()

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
        self.reference_panel.update_empty_state()
        if self.reference_list.count():
            self.reference_list.setCurrentRow(0)

    def _clear_references(self) -> None:
        owner_id = (
            self.active_draft_id
            if self.active_draft_id is not None
            else self.selected_generation_id
        )
        if owner_id is not None and self.history is not None:
            try:
                self.history.clear_references(owner_id)
            except (sqlite3.Error, OSError) as exc:
                self._log(f"Не удалось очистить референсы черновика: {exc}")
                QMessageBox.critical(self, "Ошибка референсов", str(exc))
                return
        self.references.clear()
        self.reference_list.clear()
        self._update_reference_count()
        self.reference_panel.update_empty_state()

    def _reindex_reference_items(self) -> None:
        for index in range(self.reference_list.count()):
            self.reference_list.item(index).setData(Qt.ItemDataRole.UserRole, index)

    def _update_reference_count(self) -> None:
        if not hasattr(self, "reference_count_label"):
            return
        self.reference_count_label.setText(
            f"{len(self.references)} / {self._reference_limit()}"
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
        media_type = self.generation_type
        video_duration = self.video_duration.value() if media_type == "video" else None
        video_resolution = (
            self.video_resolution_combo.currentText()
            if media_type == "video"
            else None
        )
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
        if len(self.references) > self._reference_limit():
            QMessageBox.warning(
                self, "Слишком много референсов", "Уменьшите число референсов."
            )
            return
        if media_type == "image" and any(
            reference.kind != "image" for reference in self.references
        ):
            QMessageBox.warning(
                self,
                "Неподдерживаемый референс",
                "Для генерации изображения используйте только изображения.",
            )
            return
        base_url = self.base_url_edit.text().strip().rstrip("/")
        if not base_url:
            QMessageBox.warning(self, "Нужен Base URL", "Введите адрес API.")
            return
        self.storage.set_setting("base_url", base_url)
        self.storage.set_setting("model", model)
        self.storage.set_setting("aspect_ratio", self.aspect_combo.currentText())
        self.storage.set_setting("generation_type", media_type)
        if media_type == "video":
            self.storage.set_setting("video_duration", self.video_duration.value())
            self.storage.set_setting(
                "video_resolution", self.video_resolution_combo.currentText()
            )
            self.storage.set_setting(
                "generate_audio", self.generate_audio_checkbox.isChecked()
            )
            self.storage.set_setting(
                "audio_reference_type",
                self.audio_reference_type_combo.currentData(),
            )
        self.storage.save_api_key(
            api_key, self.remember_key_checkbox.isChecked()
        )
        self._log(f"Начата генерация для модели {model}.")
        self.active_parameters = (
            prompt,
            model,
            self.aspect_combo.currentText(),
            self.negative_prompt_edit.text().strip()
            if media_type == "image"
            or bool(VIDEO_MODEL_CAPABILITIES[model]["negative_prompt"])
            else "",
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
                    media_type=media_type,
                    duration=video_duration,
                    resolution=video_resolution,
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
                media_type=media_type,
                duration=video_duration,
                resolution=video_resolution,
            )
        except (sqlite3.Error, ValueError) as exc:
            self._log(f"Не удалось обновить черновик: {exc}")
            QMessageBox.critical(
                self, "Ошибка истории", f"Не удалось обновить черновик: {exc}"
            )
            return
        self._generation_node_id = generation_id

        self.generation_type_combo.setEnabled(False)
        self.model_combo.setEnabled(False)
        self.aspect_combo.setEnabled(False)
        for widget in self.video_parameter_widgets:
            widget.setEnabled(False)
        self._video_job_id = None
        self._video_status = ""
        self._video_progress = None
        video_worker: VideoGenerationWorker | None = None
        if media_type == "video":
            client = KodikVideoClient(
                GenerationConfig(base_url, api_key),
                request_logger=self.storage.append_api_log,
            )
            video_worker = VideoGenerationWorker(
                client=client,
                prompt=prompt,
                references=self._video_input_references(),
                model=model,
                duration=video_duration or 5,
                resolution=video_resolution or "720p",
                aspect_ratio=self.active_parameters[2],
                generate_audio=self.generate_audio_checkbox.isChecked(),
                negative_prompt=self.active_parameters[3],
                video_saver=self.storage.save_video,
            )
            self.worker = video_worker
            video_worker.job_created.connect(self._video_job_created)
            video_worker.status_updated.connect(self._video_status_updated)
        else:
            client = KodikClient(
                GenerationConfig(base_url, api_key),
                request_logger=self.storage.append_api_log,
            )
            self.worker = GenerationWorker(
                client=client,
                prompt=prompt,
                references=[reference.data_uri for reference in self.references],
                model=model,
                aspect_ratio=self.active_parameters[2],
                negative_prompt=self.active_parameters[3],
            )
            self.progress.setRange(0, 0)
        self.worker.log_message.connect(self._log)
        if media_type == "video":
            assert video_worker is not None
            video_worker.result_ready.connect(self._video_generation_succeeded)
        else:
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

    def _video_input_references(self) -> list[dict[str, object]]:
        """Собрать image_url/audio_url/video_url для выбранных референсов."""
        references: list[dict[str, object]] = []
        audio_type = str(self.audio_reference_type_combo.currentData())
        for reference in self.references:
            kind = reference.kind
            reference_type = audio_type if kind == "audio" else f"{kind}_url"
            references.append(
                {
                    "type": reference_type,
                    reference_type: {"url": reference.data_uri},
                }
            )
        return references

    def _video_job_created(self, job: dict[str, Any]) -> None:
        self._video_job_id = str(job.get("id", ""))
        self._video_status = str(job.get("status", "pending"))
        if self.history is not None and self._generation_node_id is not None:
            try:
                self.history.save_video_job(
                    self._generation_node_id,
                    self._video_job_id,
                    job.get("polling_url"),
                    self._video_status,
                )
                self._update_tree_item_status(
                    self._generation_node_id, self._video_status, None
                )
            except sqlite3.Error as exc:
                self._log(f"Не удалось сохранить video job: {exc}")
        self._log(f"Video job {self._video_job_id}: {self._video_status}.")
        self._update_generation_status()

    def _video_status_updated(self, job: dict[str, Any]) -> None:
        self._video_job_id = str(job.get("id", self._video_job_id or ""))
        self._video_status = str(job.get("status", ""))
        progress = job.get("progress")
        self._video_progress = int(progress) if progress is not None else None
        if self.history is not None and self._generation_node_id is not None:
            try:
                self.history.update_video_job(
                    self._generation_node_id,
                    self._video_status,
                    self._video_progress,
                    job.get("error"),
                )
                self._update_tree_item_status(
                    self._generation_node_id,
                    self._video_status,
                    self._video_progress,
                )
            except sqlite3.Error as exc:
                self._log(f"Не удалось обновить video job: {exc}")
        if self._video_progress is not None:
            self.progress.setRange(0, 100)
            self.progress.setValue(max(0, min(100, self._video_progress)))
        self._log(
            f"Video job {self._video_job_id}: {self._video_status}"
            + (
                f" ({self._video_progress}%)."
                if self._video_progress is not None
                else "."
            )
        )
        self._update_generation_status()

    def _video_generation_succeeded(
        self,
        video_bytes: bytes,
        result_path: str,
        duration: int,
        resolution: str,
    ) -> None:
        if self.history is None or self._generation_node_id is None:
            self._generation_failed("Потерян идентификатор video job/черновика.")
            return
        saved_file = Path(result_path)
        try:
            saved_path = self.history.update_result(
                self._generation_node_id,
                video_bytes,
                media_type="video",
                duration=duration,
                resolution=resolution,
                result_path=saved_file,
            )
            self.history.finish_video_job(
                self._generation_node_id, "completed", 100, None
            )
            self.history.clear_video_job(self._generation_node_id)
        except (sqlite3.Error, OSError, ValueError) as exc:
            saved_file.unlink(missing_ok=True)
            self._log(f"Ошибка сохранения видео: {exc}")
            QMessageBox.critical(
                self, "Ошибка сохранения", f"Не удалось сохранить видео: {exc}"
            )
            return
        self._video_status = "completed"
        self._video_progress = 100
        self.active_draft_id = None
        self._refresh_tree(self._generation_node_id)
        self._display_media(Path(saved_path), "video")
        self.add_result_reference_button.setEnabled(True)
        self._log(f"Видео сохранено: {saved_path}")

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
                    media_type="image",
                )
                self.history.update_result(sibling_id, image_data)
        except (sqlite3.Error, OSError, ValueError) as exc:
            self._log(f"Ошибка сохранения результата: {exc}")
            QMessageBox.critical(
                self, "Ошибка сохранения", f"Не удалось сохранить результат: {exc}"
            )
            return
        self.active_draft_id = None
        self._refresh_tree(self._generation_node_id)
        if first_path:
            self._set_current_image(first_path)
        self._log(f"Получено изображений: {len(images)}.")

    def _generation_failed(self, message: str) -> None:
        self._log(f"Ошибка генерации: {message}")
        if (
            self.generation_type == "video"
            and self.history is not None
            and self._generation_node_id is not None
        ):
            try:
                self.history.update_video_job(
                    self._generation_node_id, "failed", None, message
                )
                self._update_tree_item_status(
                    self._generation_node_id, "failed", None
                )
            except sqlite3.Error as exc:
                self._log(f"Не удалось сохранить ошибку video job: {exc}")
        QMessageBox.critical(self, "Ошибка генерации", message)

    def _generation_timed_out_message(self, message: str) -> None:
        self._generation_timed_out = True
        self.generation_timer.stop()
        self._log(
            f"{message} Сервер мог продолжить обработку запроса."
        )
        if (
            self.generation_type == "video"
            and self.history is not None
            and self._generation_node_id is not None
        ):
            try:
                self.history.update_video_job(
                    self._generation_node_id, "in_progress", None, message
                )
                self._update_tree_item_status(
                    self._generation_node_id, "in_progress", None
                )
            except sqlite3.Error as exc:
                self._log(f"Не удалось сохранить таймаут video job: {exc}")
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
        if self.generation_type == "video":
            details = (
                f"Video job {self._video_job_id or 'создаётся'}"
                f" | {self._video_status or 'ожидание'}"
            )
            if self._video_progress is not None:
                details += f" | {self._video_progress}%"
            self.progress_status.setText(
                f"{details} | прошло {minutes:02d}:{seconds:02d}"
            )
            return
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
        self.progress.setRange(0, 0)
        self.generation_type_combo.setEnabled(True)
        self.model_combo.setEnabled(True)
        self.aspect_combo.setEnabled(True)
        for widget in self.video_parameter_widgets:
            widget.setEnabled(True)
        self._video_job_id = None
        self._video_status = ""
        self._video_progress = None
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

    def _update_tree_item_status(
        self, generation_id: int, status: str, progress: int | None
    ) -> None:
        """Обновить текст узла истории по идентификатору без перестройки дерева."""
        def find_item(item: QTreeWidgetItem) -> QTreeWidgetItem | None:
            if int(item.data(0, Qt.ItemDataRole.UserRole) or -1) == generation_id:
                return item
            for index in range(item.childCount()):
                found = find_item(item.child(index))
                if found is not None:
                    return found
            return None

        item: QTreeWidgetItem | None = None
        for index in range(self.history_tree.topLevelItemCount()):
            item = find_item(self.history_tree.topLevelItem(index))
            if item is not None:
                break
        if item is None:
            return
        text = item.text(0)
        for marker in (" | pending", " | in_progress", " | failed"):
            text = text.split(marker, 1)[0]
        suffix = f" | {status}"
        if progress is not None:
            suffix += f" {progress}%"
        item.setText(0, text + suffix)

    def _create_tree_item(self, node: dict[str, Any]) -> QTreeWidgetItem:
        generation_id = int(node["id"])
        title = f"ID {generation_id} | {node['model']} | {node['created_at']}"
        media_type = str(node.get("media_type", "image"))
        image_path = str(node["image_path"])
        if media_type == "video":
            title += " | Видео"
            job_status = str(node.get("job_status") or "")
            if not image_path and job_status in {"pending", "in_progress", "failed"}:
                progress = node.get("job_progress")
                status_text = (
                    f"{job_status} {progress}%"
                    if progress is not None
                    else job_status
                )
                title += f" | {status_text}"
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
        if image_path and media_type == "image" and Path(image_path).is_file():
            try:
                item.setIcon(
                    0, QIcon(create_thumbnail(Path(image_path).read_bytes(), 64))
                )
            except (OSError, ValueError):
                pass
        elif image_path and media_type == "video":
            item.setIcon(
                0, QApplication.style().standardIcon(QStyle.StandardPixmap.SP_MediaPlay)
            )
        else:
            if not image_path:
                item.setText(0, title + " | Черновик")
                item.setIcon(
                    0, QApplication.style().standardIcon(
                        QStyle.StandardPixmap.SP_FileIcon
                    )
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
            self.current_image_path = None
            self.current_media_type = "image"
            self._stop_video_player()
            self.preview_stack.setCurrentIndex(0)
            self.preview.clear("Результат появится здесь")
            self._set_video_controls_enabled(False)
            self._clear_reference_list_without_persistence()
            self._set_image_actions_enabled(False)
            self.add_result_reference_button.setEnabled(False)
            return
        generation_id = int(current.data(0, Qt.ItemDataRole.UserRole))
        self.selected_generation_id = generation_id
        self._stop_video_player()
        try:
            node = self.history.get_node(generation_id)
            if node is None:
                return
            image_path = str(node["image_path"])
            if image_path:
                self.active_draft_id = None
                media_type = str(node.get("media_type", "image"))
                type_index = self.generation_type_combo.findData(media_type)
                if type_index >= 0:
                    self.generation_type_combo.setCurrentIndex(type_index)
                result_path = Path(image_path)
                if result_path.is_file():
                    self._display_media(result_path, media_type)
                    self.add_result_reference_button.setEnabled(True)
                else:
                    self.current_image_path = None
                    self.current_media_type = media_type
                    self.preview_stack.setCurrentIndex(0)
                    self.preview.clear("Не удалось открыть результат")
                    self._set_video_controls_enabled(False)
                    self._set_image_actions_enabled(False)
                    self.add_result_reference_button.setEnabled(False)
                self._load_node_references(generation_id)
            else:
                self.current_image_path = None
                self.current_media_type = str(node.get("media_type", "image"))
                self._set_video_controls_enabled(False)
                self.preview_stack.setCurrentIndex(0)
                if (
                    str(node.get("media_type", "image")) == "video"
                    and str(node.get("job_status") or "") in {
                        "pending", "in_progress", "failed"
                    }
                ):
                    status = str(node.get("job_status") or "")
                    progress = node.get("job_progress")
                    status_label = (
                        f"{status} {progress}%"
                        if progress is not None
                        else status
                    )
                    self.preview.clear(f"Видео в обработке / статус: {status_label}")
                else:
                    self.preview.clear("Черновик")
                self._set_image_actions_enabled(False)
                self.add_result_reference_button.setEnabled(False)
                self.active_draft_id = generation_id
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
        self.reference_panel.update_empty_state()

    def _load_draft_fields(self, node: dict[str, Any]) -> None:
        """Подставить параметры выбранного черновика в форму генерации."""
        media_type = str(node.get("media_type", "image"))
        type_index = self.generation_type_combo.findData(media_type)
        if type_index >= 0:
            self.generation_type_combo.setCurrentIndex(type_index)
        self.prompt_edit.setPlainText(str(node["prompt"]))
        self.negative_prompt_edit.setText(str(node["negative_prompt"]))
        model_index = self.model_combo.findData(node["model"])
        if model_index >= 0:
            self.model_combo.setCurrentIndex(model_index)
        aspect_index = self.aspect_combo.findText(node["aspect_ratio"])
        if aspect_index >= 0:
            self.aspect_combo.setCurrentIndex(aspect_index)
        if node.get("duration") is not None:
            self.video_duration.setValue(int(node["duration"]))
        if node.get("resolution"):
            resolution_index = self.video_resolution_combo.findText(
                str(node["resolution"])
            )
            if resolution_index >= 0:
                self.video_resolution_combo.setCurrentIndex(resolution_index)

    def _load_draft_references(self, generation_id: int) -> None:
        """Загрузить сохранённые референсы черновика в левую панель."""
        self._load_node_references(generation_id)

    def _load_node_references(self, generation_id: int) -> None:
        """Загрузить референсы выбранного узла из локальной истории."""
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
                mime_type = str(reference.get("mime_type") or "image/png")
                data_uri = file_to_data_uri(path, mime_type)
                kind = str(reference.get("kind", "image"))
                thumbnail = create_thumbnail(raw_data) if kind == "image" else None
            except (OSError, ValueError) as exc:
                self._log(f"Не удалось загрузить референс {path.name}: {exc}")
                continue
            self.references.append(
                ReferenceImage(
                    path,
                    data_uri,
                    int(reference["id"]),
                    kind,
                    mime_type,
                )
            )
            item = QListWidgetItem(
                f"{reference['original_name'] or path.name}\n"
                f"{kind} | {len(raw_data) / 1024:.1f} KB"
            )
            if thumbnail is not None:
                item.setIcon(QIcon(thumbnail))
            else:
                icon = (
                    QStyle.StandardPixmap.SP_MediaVolume
                    if kind == "audio"
                    else QStyle.StandardPixmap.SP_MediaPlay
                )
                item.setIcon(QApplication.style().standardIcon(icon))
            item.setData(Qt.ItemDataRole.UserRole, len(self.references) - 1)
            self.reference_list.addItem(item)
        self._update_reference_count()
        self.reference_panel.update_empty_state()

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
        copy_prompt_action = menu.addAction("Копировать промпт")
        create_action = menu.addAction("Создать генерацию от этого узла")
        references_action = menu.addAction("Показать референсы")
        add_result_action = menu.addAction("Добавить результат в референсы")
        add_result_action.setEnabled(bool(node["image_path"]))
        check_video_action = None
        if (
            str(node.get("media_type", "image")) == "video"
            and str(node.get("job_status") or "") in {
                "pending", "in_progress", "failed"
            }
            and node.get("job_id")
        ):
            check_video_action = menu.addAction("Проверить статус видео")
        menu.addSeparator()
        delete_action = menu.addAction(
            "Удалить задачу"
            if str(node.get("media_type", "image")) == "video"
            and str(node.get("job_status") or "") in {"pending", "in_progress", "failed"}
            else "Удалить ветку"
        )
        action = menu.exec(self.history_tree.viewport().mapToGlobal(position))
        if action == copy_prompt_action:
            QGuiApplication.clipboard().setText(str(node.get("prompt") or ""))
        elif action == create_action:
            self._create_child_draft(generation_id)
        elif action == references_action:
            self._show_node_references(generation_id)
        elif action == add_result_action:
            self._add_selected_result_as_reference()
        elif action == check_video_action:
            if self.resume_worker is None or not self.resume_worker.isRunning():
                config = GenerationConfig(
                    base_url=self.base_url_edit.text().strip() or DEFAULT_BASE_URL,
                    api_key=self.api_key_edit.text().strip(),
                )
                self.resume_worker = ResumeVideoJobsWorker(
                    lambda cfg: KodikVideoClient(
                        cfg,
                        request_logger=self.storage.append_api_log,
                    ),
                    config,
                    [node],
                    self.storage.save_video,
                    self._log,
                )
                self.resume_worker.job_updated.connect(self._on_resume_job_updated)
                self.resume_worker.log_message.connect(self._log)
                self.resume_worker.finished_all.connect(self._resume_finished)
                self.resume_worker.start()
                self._log(
                    f"Проверка video job {node.get('job_id')} запущена вручную."
                )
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
            child_media_type = (
                "video"
                if parent.get("media_type", "image") == "image"
                else self.generation_type
            )
            type_index = self.generation_type_combo.findData(child_media_type)
            if type_index >= 0:
                self.generation_type_combo.setCurrentIndex(type_index)
            child_model = (
                parent["model"]
                if child_media_type == parent.get("media_type", "image")
                else self.model_combo.currentData()
            )
            child_aspect = str(parent["aspect_ratio"])
            if self.aspect_combo.findText(child_aspect) < 0:
                child_aspect = self.aspect_combo.currentText()
            self._clear_reference_list_without_persistence()
            generation_id = self.history.create_draft(
                parent_id,
                str(parent["prompt"]),
                str(parent["negative_prompt"]),
                str(child_model),
                child_aspect,
                [],
                media_type=child_media_type,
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
                draft_media_type = self.generation_type
                draft_model = (
                    node["model"]
                    if draft_media_type == node.get("media_type", "image")
                    else self.model_combo.currentData()
                )
                draft_aspect = str(node["aspect_ratio"])
                if self.aspect_combo.findText(draft_aspect) < 0:
                    draft_aspect = self.aspect_combo.currentText()
                target_id = self.history.create_draft(
                    int(node["id"]),
                    str(node["prompt"]),
                    str(node["negative_prompt"]),
                    str(draft_model),
                    draft_aspect,
                    [],
                    media_type=draft_media_type,
                )
                self._refresh_tree(target_id)
            kind = str(node.get("media_type", "image"))
            self.history.add_reference(
                target_id,
                image_bytes,
                result_path.name,
                kind=kind,
                mime_type="video/mp4" if kind == "video" else "image/png",
            )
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
                if reference.get("kind") == "image":
                    try:
                        item.setIcon(QIcon(create_thumbnail(path.read_bytes(), 96)))
                    except (OSError, ValueError) as exc:
                        self._log(f"Не удалось показать референс {path.name}: {exc}")
                else:
                    icon = (
                        QStyle.StandardPixmap.SP_MediaVolume
                        if reference.get("kind") == "audio"
                        else QStyle.StandardPixmap.SP_MediaPlay
                    )
                    item.setIcon(QApplication.style().standardIcon(icon))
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
                self.current_media_type = "image"
                self._stop_video_player()
                self._set_video_controls_enabled(False)
                self.preview_stack.setCurrentIndex(0)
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

    def _stop_video_player(self) -> None:
        """Остановить плеер и освободить текущий источник."""
        self.video_player.stop()
        self.video_player.setSource(QUrl())

    def _play_result_video(self) -> None:
        """Запустить воспроизведение выбранного результата."""
        self.video_player.play()

    def _set_video_controls_enabled(self, enabled: bool) -> None:
        for button in (
            self.video_play_button,
            self.video_pause_button,
            self.video_stop_button,
        ):
            button.setEnabled(enabled)

    def _display_media(self, media_path: Path, media_type: str) -> None:
        """Показать выбранное изображение или видео в соответствующей странице."""
        self.current_image_path = media_path
        self.current_media_type = media_type
        if media_type == "video":
            self.preview.clear("Видеофайл")
            self.preview_stack.setCurrentIndex(1)
            self._stop_video_player()
            self.video_player.setSource(
                QUrl(self.storage.get_media_url(media_path))
            )
            self._set_video_controls_enabled(True)
            self.open_button.setEnabled(True)
            self.save_as_button.setEnabled(True)
            self.copy_button.setEnabled(False)
            return
        self._stop_video_player()
        self._set_video_controls_enabled(False)
        self.preview_stack.setCurrentIndex(0)
        self.preview.set_image(media_path)
        enabled = not self.preview.source_pixmap.isNull()
        self.open_button.setEnabled(enabled)
        self.save_as_button.setEnabled(enabled)
        self.copy_button.setEnabled(enabled)

    def _set_current_image(self, image_path: Path) -> None:
        self._display_media(image_path, "image")

    def _open_current_image(self) -> None:
        if self.current_image_path:
            QDesktopServices.openUrl(
                QUrl(self.storage.get_media_url(self.current_image_path))
            )

    def _save_current_image_as(self) -> None:
        if not self.current_image_path:
            return
        media_filter = (
            "Video (*.mp4)"
            if self.current_media_type == "video"
            else IMAGE_FILTER
        )
        destination, _ = QFileDialog.getSaveFileName(
            self, "Сохранить файл", self.current_image_path.name, media_filter
        )
        if destination:
            try:
                Path(destination).write_bytes(self.current_image_path.read_bytes())
            except OSError as exc:
                QMessageBox.critical(self, "Ошибка сохранения", str(exc))

    def _copy_current_image(self) -> None:
        if self.current_image_path and self.current_media_type == "image":
            image = QImage(str(self.current_image_path))
            if not image.isNull():
                QGuiApplication.clipboard().setImage(image)

    def closeEvent(self, event) -> None:
        self.storage.set_setting("base_url", self.base_url_edit.text().strip())
        self.storage.set_setting("model", self.model_combo.currentData())
        self.storage.set_setting("aspect_ratio", self.aspect_combo.currentText())
        self.storage.set_setting("generation_type", self.generation_type)
        self.storage.set_setting("video_duration", self.video_duration.value())
        self.storage.set_setting(
            "video_resolution", self.video_resolution_combo.currentText()
        )
        self.storage.set_setting(
            "generate_audio", self.generate_audio_checkbox.isChecked()
        )
        self.storage.set_setting(
            "audio_reference_type", self.audio_reference_type_combo.currentData()
        )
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
