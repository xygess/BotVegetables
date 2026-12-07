import json

from settings import ConfigurationError, get_settings

DATA_DIR = get_settings().data_dir
for filename in ("adress.json", "orders.json", "users.json", "vegetables.json"):
    if not (DATA_DIR / filename).is_file():
        raise ConfigurationError(
            f"В каталоге BOT_DATA_DIR отсутствует файл {filename}."
        )


def read_pizzeria():
    with open(DATA_DIR / "adress.json", encoding="utf8") as f:
        piz = json.load(f)
    return list(piz.values())


def write_pizzeria(pizzeria):
    out = {}
    for index, adress in enumerate(pizzeria):
        out[index] = adress
    with open(DATA_DIR / "adress.json", "w", encoding="utf8") as f:
        json.dump(out, f, ensure_ascii=False, indent=4)


def read_order():
    with open(DATA_DIR / "orders.json", encoding="utf8") as f:
        ord = json.load(f)
    return ord


def write_order(ord):
    with open(DATA_DIR / "orders.json", "w", encoding="utf8") as f:
        json.dump(ord, f, ensure_ascii=False, indent=4)


def read_clients():
    with open(DATA_DIR / "users.json", encoding="utf8") as f:
        clients = json.load(f)
    return clients


def write_clients(clients):
    with open(DATA_DIR / "users.json", "w", encoding="utf8") as f:
        json.dump(clients, f, ensure_ascii=False, indent=4)


def save_client(user_id):
    clients = read_clients()
    if user_id not in clients["users"]:
        clients["users"].append(user_id)
        write_clients(clients)


with open(DATA_DIR / "vegetables.json", encoding="utf8") as f:
    veg = json.load(f)
