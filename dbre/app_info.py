"""Metadados compartilhados pela inicialização e pela interface."""

import os
from pathlib import Path

APP_TITLE = 'Assistente de Engenharia Reversa'
APP_TITLE_EN = 'Database Reverse Engineering Assistant'
APP_DIR = Path(__file__).resolve().parent.parent
SERVICE = 'AssistenteEngenhariaReversa'
_PACKAGED_ASSETS = Path(__file__).resolve().parent / 'assets'
ASSETS_DIR = _PACKAGED_ASSETS if _PACKAGED_ASSETS.is_dir() else APP_DIR / 'assets'
WINDOW_ICON = str(ASSETS_DIR / ('database.ico' if os.name == 'nt' else 'database.png'))


def app_version():
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version('dbre')
    except PackageNotFoundError:
        import tomllib

        try:
            with (APP_DIR / 'pyproject.toml').open('rb') as file:
                return str(tomllib.load(file)['project']['version'])
        except (OSError, KeyError, ValueError):
            return 'Desconhecida'
