import os

import pytest

from bot.handlers.actions import verify_profile
from core.filters import Filters
from services import vault


def test_encrypted_credentials_round_trip(tmp_path, monkeypatch):
    monkeypatch.setattr(vault, "DATA", tmp_path)
    monkeypatch.delenv("FINDER_VAULT_KEY", raising=False)
    values = {"token": "test secret only", "owner": 12, "session": "test session only"}
    vault.save(values)
    path = tmp_path / "credentials.bin"
    assert b"test secret only" not in path.read_bytes()
    assert vault.load() == values
    if os.name != "nt":
        assert (tmp_path / "vault.key").stat().st_mode & 0o077 == 0
    vault.save({**values, "owner": 13})
    assert vault.load()["owner"] == 13


def test_profile_import_checks_structure():
    good = {
        "version": 1,
        "filters": Filters(theme="Рок").model_dump(),
        "lex": {"custom": ["note"], "categories": {"Рок": ["rock"]}},
    }
    assert verify_profile(good)["lex"] == good["lex"]
    for broken in [
        {"version": 2},
        {"filters": {}},
        {"version": 1, "filters": {}, "lex": {"custom": [False]}},
        {"version": 1, "filters": {"theme": "missing"}},
    ]:
        with pytest.raises(ValueError):
            verify_profile(broken)
