import os
from pathlib import Path

from dotenv import load_dotenv
from pydantic import BaseModel, Field, SecretStr

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")
HOST_DATA = Path("/data")
DEFAULT_DATA = HOST_DATA / "username-finder" if os.name == "posix" and HOST_DATA.is_dir() and os.access(HOST_DATA, os.W_OK) else ROOT / "data"
DATA = Path(os.environ.get("FINDER_DATA", DEFAULT_DATA)).resolve()


class Config(BaseModel):
    token: SecretStr
    owner: int | None = Field(default=None, gt=0)
    route: SecretStr = SecretStr("direct")
    api_id: int = 0
    api_hash: SecretStr = SecretStr("")
    session: SecretStr = SecretStr("")

    @classmethod
    def load(cls):
        from services.vault import load

        values = load()
        for env, key in {
            "BOT_TOKEN": "token",
            "OWNER_ID": "owner",
            "API_ID": "api_id",
            "API_HASH": "api_hash",
            "MT_SESSION": "session",
        }.items():
            if os.getenv(env):
                values[key] = os.environ[env]
        if not values.get("token"):
            raise ValueError("Укажите BOT_TOKEN на хостинге или запустите мастер настройки.")
        return cls.model_validate(values)
