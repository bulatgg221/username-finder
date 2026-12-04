"""Local encrypted credentials. Windows uses current-user DPAPI. POSIX supports an external key."""

import ctypes
import json
import os
import tempfile
from ctypes import wintypes
from pathlib import Path

from cryptography.fernet import Fernet

from config import DATA


def _dpapi(data, decrypt):
    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("ptr", ctypes.POINTER(ctypes.c_ubyte))]

    raw = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    src, out = Blob(len(data), raw), Blob()
    fn = ctypes.windll.crypt32.CryptUnprotectData if decrypt else ctypes.windll.crypt32.CryptProtectData
    if not fn(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(out)):
        raise ctypes.WinError()
    try:
        return ctypes.string_at(out.ptr, out.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.cast(out.ptr, ctypes.c_void_p))


def _crypt(data, decrypt):
    if os.name == "nt":
        return _dpapi(data, decrypt)
    key = os.getenv("FINDER_VAULT_KEY")
    if not key:
        path = DATA / "vault.key"
        if not path.exists() and not decrypt:
            with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as f:
                f.write(Fernet.generate_key())
        key = path.read_bytes().strip()
    cipher = Fernet(key)
    return cipher.decrypt(data) if decrypt else cipher.encrypt(data)


def load():
    path = DATA / "credentials.bin"
    return json.loads(_crypt(path.read_bytes(), True)) if path.exists() else {}


def save(values):
    DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
    payload = _crypt(json.dumps(values).encode(), False)
    fd, tmp = tempfile.mkstemp(dir=DATA)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, DATA / "credentials.bin")
    finally:
        Path(tmp).unlink(missing_ok=True)
