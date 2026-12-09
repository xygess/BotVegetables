import importlib
import json
import os
import stat
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

import settings


@pytest.fixture
def storage(tmp_path):
    for name, value in {
        "orders": {"0": {"pizzeria": "Старая точка"}},
        "users": {"users": [1]},
        "adress": {"0": "Старая точка"},
        "vegetables": ["Лук"],
    }.items():
        (tmp_path / f"{name}.json").write_text(json.dumps(value), encoding="utf-8")
    with (
        patch.dict(sys.modules),
        patch.object(
            settings, "get_settings", return_value=SimpleNamespace(data_dir=tmp_path)
        ),
    ):
        sys.modules.pop("storage", None)
        yield importlib.import_module("storage")


@pytest.fixture(
    params=[
        ("order", "orders.json", {"1": {"pizzeria": "Новая точка"}}),
        ("clients", "users.json", {"users": [2, 3]}),
        ("pizzeria", "adress.json", ["Новая точка", "Ещё одна"]),
    ],
    ids=["orders", "clients", "pizzerias"],
)
def case(storage, tmp_path, request):
    kind, filename, data = request.param
    return SimpleNamespace(
        path=tmp_path / filename,
        data=data,
        write=getattr(storage, f"write_{kind}"),
        read=getattr(storage, f"read_{kind}"),
        encoded=dict(enumerate(data)) if kind == "pizzeria" else data,
    )


def test_round_trip(case):
    entries = set(case.path.parent.iterdir())
    case.write(case.data)
    assert case.read() == case.data
    assert (
        case.path.read_bytes()
        == json.dumps(case.encoded, ensure_ascii=False, indent=4).encode()
    )
    assert set(case.path.parent.iterdir()) == entries


def test_private_permissions(case):
    case.path.chmod(0o644)
    case.write(case.data)
    assert stat.S_IMODE(case.path.stat().st_mode) == 0o600


@pytest.mark.parametrize("failure", ["serialization", "write", "file_sync", "replace"])
def test_failed_write_preserves_previous_file(case, failure, monkeypatch):
    entries = set(case.path.parent.iterdir())
    previous = case.path.read_bytes()
    previous_data = case.read()
    data = case.data
    error = OSError

    def fail(*args):
        raise OSError("injected failure")

    if failure == "serialization":
        # The encoder emits the first entries before encountering this value.
        data = (
            [*data, object()] if isinstance(data, list) else {**data, "bad": object()}
        )
        error = TypeError
    elif failure == "write":

        def partial_write(value, stream, **kwargs):
            stream.write("{")
            stream.flush()
            fail()

        monkeypatch.setattr(json, "dump", partial_write)
    elif failure == "file_sync":
        monkeypatch.setattr(os, "fsync", fail)
    else:
        monkeypatch.setattr(os, "replace", fail)

    with pytest.raises(error):
        case.write(data)
    assert case.path.read_bytes() == previous
    assert case.read() == previous_data
    assert set(case.path.parent.iterdir()) == entries


@pytest.mark.skipif(os.name != "posix", reason="directory fsync is POSIX-specific")
def test_sync_and_replace_order(case, monkeypatch):
    events = []
    fsync, replace = os.fsync, os.replace

    def sync(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            events.append("directory")
        else:
            assert os.fstat(fd).st_size == len(
                json.dumps(case.encoded, ensure_ascii=False, indent=4).encode()
            )
            events.append("file")
        fsync(fd)

    def publish(source, target):
        source = Path(source)
        assert source.parent == case.path.parent and source != case.path
        assert Path(target) == case.path
        assert stat.S_IMODE(source.stat().st_mode) == 0o600
        events.append("replace")
        replace(source, target)

    monkeypatch.setattr(os, "fsync", sync)
    monkeypatch.setattr(os, "replace", publish)
    case.write(case.data)
    assert events == ["file", "replace", "directory"]


@pytest.mark.skipif(os.name != "posix", reason="directory fsync is POSIX-specific")
def test_directory_sync_error_after_publication(case, monkeypatch):
    entries = set(case.path.parent.iterdir())
    fsync = os.fsync

    def sync(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            raise OSError("directory sync failed")
        fsync(fd)

    monkeypatch.setattr(os, "fsync", sync)
    with pytest.raises(OSError, match="directory sync failed"):
        case.write(case.data)
    assert case.read() == case.data
    assert set(case.path.parent.iterdir()) == entries
