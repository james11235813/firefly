import sys


def main():
    import multiprocessing
    multiprocessing.freeze_support()      # report video renders in worker processes (also in a frozen .exe)
    if "--reports" in sys.argv:
        from .reports.__main__ import main as reports_main
        i = sys.argv.index("--reports")
        sys.exit(reports_main(sys.argv[i + 1:]))

    if sys.platform == "win32":
        # own taskbar identity, so Windows shows our icon instead of grouping under pythonw.exe
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Infotech.SonicFire.TestBench")
        except Exception:
            pass

    from PySide6.QtWidgets import QApplication

    from . import APP_NAME
    from .ui import theme
    from .ui.main_window import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    theme.apply(app)
    app.setWindowIcon(theme.app_icon())
    w = MainWindow()
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
