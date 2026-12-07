import importlib
import json
import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import settings


class ConfigurationTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.data = self.root / "local"
        self.data.mkdir()
        for name, value in {
            "adress": {},
            "orders": {},
            "users": {"users": []},
            "vegetables": ["Лук"],
        }.items():
            (self.data / f"{name}.json").write_text(json.dumps(value), encoding="utf8")

        self.env = dict(
            APP_ENV="test",
            VK_TOKEN="fixture",
            VK_ADMIN_IDS="1, 2",
            BOT_DATA_DIR="local",
        )
        for context in (
            patch.object(settings, "PROJECT_DIR", self.root),
            patch.dict(os.environ, self.env, clear=True),
        ):
            context.start()
            self.addCleanup(context.stop)
        settings.get_settings.cache_clear()
        self.addCleanup(settings.get_settings.cache_clear)

    def test_dotenv_and_environment(self) -> None:
        del os.environ["VK_ADMIN_IDS"]
        (self.root / ".env").write_text("VK_TOKEN=file-token\nVK_ADMIN_IDS=3, 4\n")
        config = settings.get_settings()
        self.assertEqual(config.vk_token, "fixture")
        self.assertEqual(config.vk_admin_ids, [3, 4])
        self.assertEqual(config.data_dir, self.data)
        self.assertNotIn(config.vk_token, repr(config))

    def test_required_settings(self) -> None:
        for key in self.env:
            with self.subTest(key=key), patch.dict(os.environ):
                del os.environ[key]
                with self.assertRaisesRegex(settings.ConfigurationError, key):
                    settings.get_settings()

    def test_invalid_settings(self) -> None:
        (self.root / "data").mkdir()
        for key, values in {
            "VK_ADMIN_IDS": ["", "1,", "-1", "0", "1,x"],
            "APP_ENV": ["staging"],
            "BOT_DATA_DIR": ["missing", "data"],
            "VK_TOKEN": ["secret with spaces", " "],
        }.items():
            for value in values:
                with self.subTest(key=key), patch.dict(os.environ, {key: value}):
                    with self.assertRaisesRegex(
                        settings.ConfigurationError, key
                    ) as error:
                        settings.get_settings()
                    if key == "VK_TOKEN" and value.strip():
                        self.assertNotIn(value, str(error.exception))

    def test_storage_and_loader(self) -> None:
        with patch.dict(sys.modules), patch("vkbottle.bot.Bot") as bot_class:
            storage = importlib.import_module("storage")
            loader = importlib.import_module("loader")
            self.assertIs(loader.bot, bot_class.return_value)
            self.assertEqual(loader.adm, [1, 2])
            bot_class.assert_called_once_with(token="fixture")
            importlib.import_module("handlers.order")
            importlib.import_module("handlers.admin")
            self.assertEqual(storage.veg, ["Лук"])
            storage.write_pizzeria(["Точка"])
            self.assertEqual(storage.read_pizzeria(), ["Точка"])
            storage.write_order({"1": {"status": "pending"}})
            self.assertEqual(storage.read_order(), {"1": {"status": "pending"}})
            storage.save_client(2)
            self.assertEqual(storage.read_clients(), {"users": [2]})

    def test_missing_storage_file(self) -> None:
        for path in self.data.glob("*.json"):
            with self.subTest(file=path.name), patch.dict(sys.modules):
                path.unlink()
                with self.assertRaisesRegex(settings.ConfigurationError, path.name):
                    importlib.import_module("storage")
                path.write_text("{}")
