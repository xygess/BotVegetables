import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

PROJECT_DIR = Path(__file__).resolve().parent


class ConfigurationError(ValueError):
    """Ошибка конфигурации, которую можно безопасно показать при запуске."""


@dataclass(frozen=True)
class Settings:
    app_env: str
    vk_token: str = field(repr=False)
    vk_admin_ids: list[int]
    data_dir: Path


def _required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise ConfigurationError(f"Задайте обязательную переменную {name}.")
    return value


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    load_dotenv(PROJECT_DIR / ".env", override=False, interpolate=False)

    app_env = _required("APP_ENV")
    if app_env not in {"development", "test", "production"}:
        raise ConfigurationError(
            "APP_ENV должен быть development, test или production."
        )

    token = _required("VK_TOKEN")
    if any(char.isspace() for char in token):
        raise ConfigurationError("VK_TOKEN содержит пробельные символы.")

    items = [item.strip() for item in _required("VK_ADMIN_IDS").split(",")]
    try:
        if not all(item.isascii() and item.isdecimal() for item in items):
            raise ValueError
        admin_ids = [int(item) for item in items]
        if min(admin_ids) <= 0:
            raise ValueError
    except ValueError:
        raise ConfigurationError(
            "VK_ADMIN_IDS должен содержать положительные целые ID через запятую."
        ) from None

    data_dir = (PROJECT_DIR / _required("BOT_DATA_DIR")).resolve()
    if not data_dir.is_dir():
        raise ConfigurationError(
            "BOT_DATA_DIR должен указывать на существующий каталог."
        )
    legacy_dir = (PROJECT_DIR / "data").resolve()
    if app_env != "production" and data_dir.is_relative_to(legacy_dir):
        raise ConfigurationError(
            "Для разработки и тестов укажите отдельный BOT_DATA_DIR вне data/."
        )

    return Settings(app_env, token, admin_ids, data_dir)
