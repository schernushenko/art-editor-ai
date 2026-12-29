"""Точка входа приложения Kodik Image Studio."""

import sys

from PySide6.QtWidgets import QApplication

from ui.main_window import MainWindow


def main() -> int:
    """Создать приложение и запустить основной цикл Qt."""
    app = QApplication(sys.argv)
    app.setApplicationName("Kodik Image Studio")
    app.setOrganizationName("KodikImageStudio")

    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
