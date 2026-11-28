"""PyInstaller finds this hook through the pyinstaller40 entry point, so hosts bundle the spec without listing it."""
from pathlib import Path


def get_hook_dirs() -> list[str]:
    return [str(Path(__file__).resolve().parent)]
