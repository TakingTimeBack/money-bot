"""
The key vault: where your API keys are kept.

First choice is Windows Credential Manager (through the "keyring" library),
the same safe place Windows uses for its own saved passwords.

If that isn't available, keys go into an encrypted file (vault.dat in your
Money Bot data folder). On Windows the file is encrypted with Windows' own
DPAPI, which ties it to your Windows user account: copied to another PC or
another account, it can't be read. On other systems a weaker scramble is used
and the app says so.

Keys are never written to plain text files and never printed or logged.
"""
import base64
import ctypes
import getpass
import hashlib
import json
import os
import platform
import sys

from core.config import data_file

SERVICE = "MoneyBot"

try:
    import keyring  # Windows Credential Manager on Windows
    from keyring.errors import KeyringError
except Exception:                       # pragma: no cover - optional
    keyring = None
    KeyringError = Exception


# ---------- Windows DPAPI (used by the encrypted-file fallback) ----------

if sys.platform == "win32":
    from ctypes import wintypes

    class _Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    def _blob(data):
        buf = ctypes.create_string_buffer(data, len(data))
        return _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf

    def _dpapi(data, protect):
        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        blob_in, _keep = _blob(data)
        blob_out = _Blob()
        fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
        ok = fn(ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out))
        if not ok:
            raise OSError("Windows couldn't encrypt/decrypt the key vault")
        try:
            return ctypes.string_at(blob_out.pbData, blob_out.cbData)
        finally:
            kernel32.LocalFree(blob_out.pbData)


def _scramble_key():
    seed = f"{platform.node()}|{getpass.getuser()}|{SERVICE}".encode()
    return hashlib.sha256(seed).digest()


def _scramble(data):
    key = _scramble_key()
    stream = b""
    counter = 0
    while len(stream) < len(data):
        stream += hashlib.sha256(key + counter.to_bytes(8, "big")).digest()
        counter += 1
    return bytes(a ^ b for a, b in zip(data, stream))


def _encrypt(text):
    raw = text.encode("utf-8")
    if sys.platform == "win32":
        return "dpapi:" + base64.b64encode(_dpapi(raw, True)).decode()
    return "scr:" + base64.b64encode(_scramble(raw)).decode()


def _decrypt(blob):
    kind, _, payload = blob.partition(":")
    raw = base64.b64decode(payload)
    if kind == "dpapi":
        return _dpapi(raw, False).decode("utf-8")
    return _scramble(raw).decode("utf-8")


# ---------- the file fallback ----------

def _file_path():
    return data_file("vault.dat")


def _file_load():
    path = _file_path()
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _file_save(store):
    path = _file_path()
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(store, f)
    os.replace(tmp, path)


# ---------- public functions ----------

def backend_name():
    if keyring is not None:
        try:
            kr = keyring.get_keyring()
            name = type(kr).__name__
            if "fail" not in name.lower() and "null" not in name.lower():
                return "Windows Credential Manager" if sys.platform == "win32" else name
        except Exception:
            pass
    return "encrypted file (Windows DPAPI)" if sys.platform == "win32" else "scrambled file (basic protection)"


def _use_keyring():
    return backend_name() not in ("encrypted file (Windows DPAPI)", "scrambled file (basic protection)")


def set_secret(name, value):
    """Save a key. An empty value deletes it."""
    if not value:
        return delete_secret(name)
    if _use_keyring():
        try:
            keyring.set_password(SERVICE, name, value)
            return
        except KeyringError:
            pass
    store = _file_load()
    store[name] = _encrypt(value)
    _file_save(store)


def get_secret(name):
    if _use_keyring():
        try:
            value = keyring.get_password(SERVICE, name)
            if value:
                return value
        except KeyringError:
            pass
    store = _file_load()
    if name in store:
        try:
            return _decrypt(store[name])
        except Exception:
            return None
    return None


def has_secret(name):
    return bool(get_secret(name))


def delete_secret(name):
    if _use_keyring():
        try:
            keyring.delete_password(SERVICE, name)
        except Exception:
            pass
    store = _file_load()
    if name in store:
        del store[name]
        _file_save(store)


# Which keys each platform needs, with plain-English help for the setup wizard.
SECRET_FIELDS = {
    "etoro": [
        {"name": "api_key", "label": "Public API Key",
         "help": "eToro website → Settings → Trading → API Key Management → Create New Key. "
                 "Pick Demo or Real to match the mode above, tick Trading (Read + Write) and "
                 "Market Data (Read), then copy the Public API Key here."},
        {"name": "user_key", "label": "Private (User) Key",
         "help": "Shown once when you create the key, next to the public key. Copy it straight away."},
    ],
    "alpaca": [
        {"name": "key_id", "label": "API Key ID",
         "help": "alpaca.markets → log in → switch to your Paper account (top left) → "
                 "API Keys on the home page → Generate New Keys. Paper and live keys are different."},
        {"name": "secret", "label": "Secret Key",
         "help": "Shown once, under the Key ID, when you generate the keys."},
    ],
    "ibkr": [],   # IBKR logs in through its own gateway in your browser; no keys here
    "news": [
        {"name": "llm_key", "label": "Anthropic API key (optional)",
         "help": "Optional. Lets the bot summarise headlines with AI. Without it, a free "
                 "keyword reader is used. Get one at console.anthropic.com → API Keys."},
    ],
}


def secret_name(platform_key, field, mode=None):
    """eToro and Alpaca use different keys for pretend and real money, so keep both."""
    if platform_key in ("etoro", "alpaca") and mode:
        return f"{platform_key}_{mode}_{field}"
    return f"{platform_key}_{field}"
