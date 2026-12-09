import json
import os
import tempfile
from pathlib import Path

from settings import ConfigurationError, get_settings

DATA_DIR = get_settings().data_dir
for filename in ("adress.json", "orders.json", "users.json", "vegetables.json"):
    if not (DATA_DIR / filename).is_file():
        raise ConfigurationError(
            f"В каталоге BOT_DATA_DIR отсутствует файл {filename}."
        )


def _write_json(path: Path, data: object) -> None:
    temporary = tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".tmp",
        delete=False,
    )
    try:
        with temporary as stream:
            json.dump(data, stream, ensure_ascii=False, indent=4)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary.name, path)
    except BaseException:
        Path(temporary.name).unlink(missing_ok=True)
        raise

    if os.name == "posix":
        # The replacement is visible even if syncing its directory now fails.
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)


def read_pizzeria():
    with open(DATA_DIR / "adress.json", encoding="utf8") as f:
        piz = json.load(f)
    return list(piz.values())


def write_pizzeria(pizzeria):
    out = {}
    for index, adress in enumerate(pizzeria):
        out[index] = adress
    _write_json(DATA_DIR / "adress.json", out)


def read_order():
    with open(DATA_DIR / "orders.json", encoding="utf8") as f:
        ord = json.load(f)
    return ord


def write_order(ord):
    _write_json(DATA_DIR / "orders.json", ord)


def read_clients():
    with open(DATA_DIR / "users.json", encoding="utf8") as f:
        clients = json.load(f)
    return clients


def write_clients(clients):
    _write_json(DATA_DIR / "users.json", clients)


def save_client(user_id):
    clients = read_clients()
    if user_id not in clients["users"]:
        clients["users"].append(user_id)
        write_clients(clients)


def remove_client(user_id: int) -> bool:
    clients = read_clients()
    if user_id not in clients["users"]:
        return False
    clients["users"].remove(user_id)
    write_clients(clients)
    return True


with open(DATA_DIR / "vegetables.json", encoding="utf8") as f:
    veg = json.load(f)
