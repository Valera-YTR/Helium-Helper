"""Защита Secure Preferences Chromium: HMAC, зашифрованные хэши, super-MAC, реестр.

Алгоритм проверен на реальных данных Helium 159 (все 26 существующих расширений
совпадают и в Secure Preferences, и во внешнем хранилище реестра, в обеих ветках):
  legacy HMAC   = HMAC-SHA256(key=seed, device_id + path + canonical_json(value))
                  (seed у Helium пустой; у Chrome с брендингом — ресурс IDR_PREF_HASH_SEED_BIN)
  encrypted     = base64("v10" || nonce || AES-GCM(key_os_crypt, SHA256(path + canonical_json(value))))
                  (в зашифрованном хэше device_id не участвует)
  super_mac     = legacy HMAC для path="" и всего словаря protection.macs
  super_enc_hash= encrypted hash для path="" и словаря только с *_encrypted_hash ключами
  registry MAC  = HMAC-SHA256(key="ChromeRegistryHashStoreValidationSeed",
                              device_id + path + canonical_json(value))

canonical_json повторяет base::WriteJson из Chromium: ключи отсортированы, пустые
словари/списки удалены рекурсивно, строки экранированы как в base::EscapeJSONString
(в частности '<' → "\\u003C", U+2028/U+2029 → "\\u2028"/"\\u2029", управляющие
символы — hex в верхнем регистре). Без экранирования '<' не проходят проверку
расширения с "<all_urls>" — Helium при запуске удаляет такие записи как изменённые.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import tempfile
import winreg
from pathlib import Path

from . import crypto, winutil

REGISTRY_SEED = b"ChromeRegistryHashStoreValidationSeed"
LEGACY_SEED = b""


def clean_value(value):
    """Removes empty dict/list entries recursively (chromium::RemoveEmptyValueDictEntries)."""
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            cv = clean_value(v)
            if isinstance(cv, (dict, list)) and len(cv) == 0:
                continue
            out[k] = cv
        return out
    if isinstance(value, list):
        out = []
        for item in value:
            cv = clean_value(item)
            if isinstance(cv, (dict, list)) and len(cv) == 0:
                continue
            out.append(cv)
        return out
    return value


def _chromium_quote(text: str) -> str:
    """String escaping of base::EscapeJSONString (base/json/string_escape.cc).

    In particular Chromium escapes '<' as \\u003C and U+2028/U+2029, which
    Python's json.dumps does not do; control characters use uppercase hex.
    """
    out = ['"']
    for ch in text:
        code = ord(ch)
        if ch == '"':
            out.append('\\"')
        elif ch == "\\":
            out.append("\\\\")
        elif ch == "\b":
            out.append("\\b")
        elif ch == "\f":
            out.append("\\f")
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif ch == "<":
            out.append("\\u003C")
        elif code == 0x2028:
            out.append("\\u2028")
        elif code == 0x2029:
            out.append("\\u2029")
        elif code < 32:
            out.append(f"\\u{code:04X}")
        elif 0xD800 <= code <= 0xDFFF:
            # Cannot be represented in UTF-8; Chromium replaces invalid code
            # points with U+FFFD.
            out.append("\ufffd")
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def _chromium_double(value: float) -> str:
    if value != value or value in (float("inf"), float("-inf")):
        # Not representable in JSON; Chromium would not write such values.
        return "null"
    text = repr(value)
    if "e" in text or "E" in text:
        mantissa, exponent = text.lower().split("e")
        sign = ""
        if exponent.startswith(("+", "-")):
            sign, exponent = exponent[0], exponent[1:]
        exponent = exponent.lstrip("0") or "0"
        text = f"{mantissa}e{sign}{exponent}"
    if "." not in text and "e" not in text:
        text += ".0"
    if text.startswith("."):
        text = "0" + text
    elif text.startswith("-."):
        text = "-0" + text[1:]
    return text


def _chromium_json(value) -> str:
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, str):
        return _chromium_quote(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return _chromium_double(value)
    if isinstance(value, dict):
        items = []
        for key in sorted(value.keys()):
            items.append(_chromium_quote(str(key)) + ":" + _chromium_json(value[key]))
        return "{" + ",".join(items) + "}"
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(_chromium_json(item) for item in value) + "]"
    return _chromium_quote(str(value))


def canonical_json(value) -> str:
    """JSON serialization identical to base::WriteJson for cleaned values.

    Keys are sorted (base::Value::Dict is ordered), empty dict/list values are
    removed recursively, and strings are escaped like base::EscapeJSONString.
    """
    return _chromium_json(clean_value(value))


def compute_legacy_hmac(device_id: str, path: str, value, seed: bytes = LEGACY_SEED) -> str:
    msg = device_id.encode("utf-8") + path.encode("utf-8") + canonical_json(value).encode("utf-8")
    return hmac.new(seed, msg, hashlib.sha256).hexdigest().upper()


def compute_registry_hmac(device_id: str, path: str, value) -> str:
    return compute_legacy_hmac(device_id, path, value, REGISTRY_SEED)


def compute_plain_hash(device_id: str, path: str, value) -> bytes:
    # Encrypted hash (CalculateEncryptedHash) hashes path + JSON without device_id.
    msg = path.encode("utf-8") + canonical_json(value).encode("utf-8")
    return hashlib.sha256(msg).digest()


def filter_encrypted_hashes(macs: dict) -> dict:
    """Keeps only *_encrypted_hash keys/subtrees (FilterEncryptedHashesRecursive)."""
    out: dict = {}
    for k, v in macs.items():
        if k.endswith("_encrypted_hash"):
            out[k] = v
        elif isinstance(v, dict):
            sub = filter_encrypted_hashes(v)
            if sub:
                out[k] = sub
    return out


class MacContext:
    def __init__(self, helium_key: bytes, device_id: str | None = None):
        self.key = helium_key
        self.device_id = winutil.get_machine_sid() if device_id is None else device_id

    def encrypted_hash(self, path: str, value) -> str:
        digest = compute_plain_hash(self.device_id, path, value)
        blob = crypto.encrypt_blob_v10(self.key, digest)
        return base64.b64encode(blob).decode("ascii")

    def decrypt_hash(self, blob_b64: str) -> bytes | None:
        try:
            raw = base64.b64decode(blob_b64)
        except Exception:
            return None
        return crypto.decrypt_blob(self.key, raw)


def apply_extension_entries(sp: dict, entries: dict[str, dict], ctx: MacContext) -> None:
    """Adds extension entries to Secure Preferences dict and updates all authenticators in place."""
    ext_settings = sp.setdefault("extensions", {}).setdefault("settings", {})
    for eid, entry in entries.items():
        if eid in ext_settings:
            raise ValueError(f"Расширение {eid} уже есть в Secure Preferences")
        ext_settings[eid] = entry

    prot = sp.setdefault("protection", {})
    macs = prot.setdefault("macs", {})
    ext_macs = macs.setdefault("extensions", {})
    settings_macs = ext_macs.setdefault("settings", {})
    enc_map = ext_macs.setdefault("settings_encrypted_hash", {})

    for eid, entry in entries.items():
        path = f"extensions.settings.{eid}"
        settings_macs[eid] = compute_legacy_hmac(ctx.device_id, path, entry)
        enc_map[eid] = ctx.encrypted_hash(path, entry)

    prot["super_mac"] = compute_legacy_hmac(ctx.device_id, "", macs, LEGACY_SEED)
    filtered = filter_encrypted_hashes(macs)
    prot["super_encrypted_hash"] = ctx.encrypted_hash("", filtered)


def validate_secure_prefs(sp: dict, ctx: MacContext, check_all: bool = True) -> list[str]:
    """Verifies authenticators stored in Secure Preferences. Returns list of problems."""
    problems: list[str] = []
    prot = sp.get("protection", {}) or {}
    macs = prot.get("macs", {}) or {}
    ext_macs_root = (macs.get("extensions", {}) or {})
    settings_macs = ext_macs_root.get("settings", {}) or {}
    enc_map = ext_macs_root.get("settings_encrypted_hash", {}) or {}
    settings = (sp.get("extensions", {}) or {}).get("settings", {}) or {}

    if check_all:
        for eid, entry in settings.items():
            path = f"extensions.settings.{eid}"
            if eid in settings_macs:
                expected = compute_legacy_hmac(ctx.device_id, path, entry)
                if settings_macs[eid] != expected:
                    problems.append(f"HMAC не совпадает для extensions.settings.{eid}")
            if eid in enc_map:
                dec = ctx.decrypt_hash(enc_map[eid])
                if dec is None:
                    problems.append(f"Не расшифрован encrypted_hash для {eid}")
                elif dec != compute_plain_hash(ctx.device_id, path, entry):
                    problems.append(f"encrypted_hash не совпадает для {eid}")

        super_mac = prot.get("super_mac")
        if super_mac:
            expected = compute_legacy_hmac(ctx.device_id, "", macs, LEGACY_SEED)
            if super_mac != expected:
                problems.append("super_mac не совпадает")
        super_enc = prot.get("super_encrypted_hash")
        if super_enc:
            dec = ctx.decrypt_hash(super_enc)
            expected = compute_plain_hash(ctx.device_id, "", filter_encrypted_hashes(macs))
            if dec != expected:
                problems.append("super_encrypted_hash не совпадает")
    return problems


def write_secure_prefs_atomic(profile_dir: Path, sp: dict) -> None:
    path = Path(profile_dir) / "Secure Preferences"
    payload = json.dumps(sp, ensure_ascii=False, separators=(",", ":"))
    fd, tmp = tempfile.mkstemp(prefix="SecurePreferences.tmp.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def registry_settings_key(profile_dir_name: str, registry_base: str = winutil.HELIUM_REGISTRY_PATH) -> str:
    return f"{registry_base}\\PreferenceMACs\\{profile_dir_name}\\extensions.settings"


def write_registry_extension_macs(
    profile_dir_name: str,
    entries: dict[str, dict],
    device_id: str,
    registry_base: str = winutil.HELIUM_REGISTRY_PATH,
) -> list[str]:
    """Writes legacy external-validation MACs for new extension entries into HKCU registry.

    Chromium reads the key from the registry view matching its bitness, so both the
    64-bit and 32-bit views are updated (on 32-bit Windows both flags are equivalent).
    Returns list of errors for views that could not be written (empty on success).
    """
    key_path = registry_settings_key(profile_dir_name, registry_base)
    errors: list[str] = []
    views = [("64-bit", winreg.KEY_WOW64_64KEY), ("32-bit", winreg.KEY_WOW64_32KEY)]
    written = 0
    for label, flag in views:
        access = winreg.KEY_SET_VALUE | winreg.KEY_CREATE_SUB_KEY | flag
        try:
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key_path, 0, access) as key:
                for eid, entry in entries.items():
                    path = f"extensions.settings.{eid}"
                    mac = compute_registry_hmac(device_id, path, entry)
                    winreg.SetValueEx(key, eid, 0, winreg.REG_SZ, mac)
            written += 1
        except OSError as exc:
            errors.append(f"реестр ({label}): {exc}")
    if written == 0 and errors:
        raise OSError("; ".join(errors))
    return errors
