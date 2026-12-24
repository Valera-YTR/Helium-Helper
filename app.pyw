"""Точка входа для запуска двойным щелчком (без консольного окна)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from helium_migrator.gui import main  # noqa: E402

if __name__ == "__main__":
    main()
