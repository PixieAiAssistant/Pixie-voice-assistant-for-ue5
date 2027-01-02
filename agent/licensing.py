"""
licensing.py: local verification and management of Pixie Pro licenses.

Key format (JWT-like, but simpler):
    base64url(payload_json) + "." + base64url(signature)

payload_json:
    {
        "user_id": str,
        "email": str,
        "plan": "monthly" | "yearly" | "lifetime",
        "issued_at": "YYYY-MM-DDTHH:MM:SSZ",
        "expiry": "YYYY-MM-DDTHH:MM:SSZ",
        "features": int,       # bitmask (see Features)
        "machine_id": str|None # if None, the key is not bound to hardware
    }

Device binding (v1.3): the server issues an unbound key (machine_id=None).
On activation the client sends it to POST /license/activate together with its
machine_id and gets a bound key back, which it stores in config.json. Pro
counts as active only for a key bound to THIS device.

The signature is RSA-PSS (SHA256) with the private key (kept only on the VPS/offline).
Only the public key is embedded in the .exe (see PUBLIC_KEY_PEM below).

IMPORTANT: the private key must NEVER end up in the repository/exe.
Use gen_keys.py to generate the pair once, keep
private_key.pem in a safe place (VPS/password manager), and
paste public_key.pem here (or load it from a file next to this one).
"""

from __future__ import annotations

import base64
import ctypes
import hashlib
import json
import os
import platform
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path
from typing import Any, Callable, Optional

try:
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding, rsa
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.exceptions import InvalidSignature
    _CRYPTO_AVAILABLE = True
except ImportError:  # pragma: no cover - lets the module import without cryptography
    _CRYPTO_AVAILABLE = False


# ---------------------------------------------------------------------------
# Paths / base directory (compatible with Nuitka --onefile / --standalone)
# ---------------------------------------------------------------------------

def get_base_dir() -> Path:
    """Returns the folder where the .exe actually lives (or the script during development).

    In Nuitka/PyInstaller --onefile mode __file__ points to the temporary
    unpack folder, not to where the .exe itself lives. So for paths
    that must be "next to the program" (config.json, license,
    recipes), rely on sys.executable in frozen mode.

    Detection strategy (in order of priority):
      1. PyInstaller: hasattr(sys, '_MEIPASS'): use sys.executable
      2. PyInstaller --onedir / Nuitka --standalone: sys.frozen + sys.executable
      3. Nuitka --onefile: sys.frozen + sys.executable
      4. Development (python main.py): sys.frozen = False, use __file__
    """
    # PyInstaller: sys._MEIPASS points to the temporary unpack folder
    if hasattr(sys, '_MEIPASS'):
        return Path(sys.executable).resolve().parent

    is_frozen = getattr(sys, "frozen", False) or "nuitka" in sys.modules or "__compiled__" in globals()
    if is_frozen:
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def _is_frozen() -> bool:
    return (
        hasattr(sys, "_MEIPASS")
        or bool(getattr(sys, "frozen", False))
        or "nuitka" in sys.modules
        or "__compiled__" in globals()
    )


BASE_DIR = get_base_dir()
LICENSE_STATE_PATH = BASE_DIR / "pixie_license_state.json"

# Public key (RSA, 2048 bits): safe to keep in the .exe/repository.
# Matches the private_key.pem deployed on the VPS (api.pixie-ai.pro) for
# signing issued licenses. The built .exe uses ONLY this
# embedded value: a public_key.pem file next to the program is ignored,
# otherwise a user could drop in their own key and sign licenses for themselves.
# When running from source (development), a public_key.pem file next to
# licensing.py still takes priority, for tests with a local key pair.
PUBLIC_KEY_PEM = """-----BEGIN PUBLIC KEY-----
MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAin7fMnv4iDXDAfpHcVZL
adQfOWpRfgsRw/1gUmiz35/yhdBluoPLsUPCGCRXtrTLuTnu4UZw+hTcUXMT8u4V
g7aanklwuYl171O9kg6v2y1WVoV3qb5/DCg6Ami85E5XnXH3wpGKJX23FV7aaSlj
qH2rUeYRjP03DfQOeDSOHK0lX6nXKhW6+7jwz3LFU75/V4GNsJRZAyCNnSQNhbm7
vZIW1H3etZmOcdaQ7WFP8NleSmNcq+pQ2DGXqtIwLtCUirOrbBreiYxWDi4+Cs6R
M/jOhDkv50nUs45YhRYqoVaYYZ2y5cNgHve77kyZ+pIhQX1rhrZbYyPfH/xfMM7Z
OwIDAQAB
-----END PUBLIC KEY-----"""


REGISTRY_PATH = r"Software\Pixie"
CACHE_TTL_SECONDS = 24 * 60 * 60  # 24 hours

# Base URL of the license server (VPS). Used for one-time key activation
# (device binding) and a best-effort revocation check once every 24 hours; all
# other checks (signature/expiry/machine_id) are local and work without internet.
LICENSE_API_BASE = "https://api.pixie-ai.pro"
ONLINE_CHECK_TIMEOUT = 4  # seconds
ACTIVATION_TIMEOUT = 10   # seconds: first activation (one-time, the user waits for the reply)

# Reasons shown in the UI (translated by localization.translate_reason).
REASON_NEED_INTERNET = "Для первой активации нужен интернет. Проверьте подключение и попробуйте снова."
REASON_KEY_NOT_FOUND = ("Этот ключ не найден на сервере активации. Скопируйте ключ из письма целиком "
                        "(без переносов и пробелов) или напишите в поддержку.")
REASON_SERVER_ERROR = "Сервер активации вернул неожиданный ответ. Попробуйте позже."

# A license key is base64url(payload) + "." + base64url(signature). Email clients and messengers
# wrap long keys across lines and may add spaces/quotes, so everything else is dropped before the
# key is verified, sent to the server or saved.
_KEY_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_.")
_PIXIE_URI_PREFIX = "pixie://license/"


def normalize_license_key(key: str) -> str:
    """Cleans a pasted license key: whitespace/line breaks/quotes and the pixie:// prefix are removed."""
    text = str(key or "").strip()
    if text.lower().startswith(_PIXIE_URI_PREFIX):
        text = text[len(_PIXIE_URI_PREFIX):]
    return "".join(ch for ch in text if ch in _KEY_CHARS)


LICENSE_LOG_PATH = BASE_DIR / "pixie_license.log"


def _log(message: str) -> None:
    """Writes a technical line to pixie_license.log (never the key itself)."""
    try:
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        if LICENSE_LOG_PATH.exists() and LICENSE_LOG_PATH.stat().st_size > 256 * 1024:
            LICENSE_LOG_PATH.unlink()
        with open(LICENSE_LOG_PATH, "a", encoding="utf-8") as fh:
            fh.write(f"{stamp} {message}\n")
    except Exception:
        pass

# Fallback resolution of the license server address. For some users the
# router's/ISP's DNS does not answer for the pixie-ai.pro zone: then we ask for the address
# over DNS-over-HTTPS (Cloudflare, Google), and as a last resort use a known
# IP. Security does not suffer: the TLS certificate is still checked against the
# host name (SNI), so the server cannot be spoofed this way.
_LICENSE_HOST = "api.pixie-ai.pro"
_DOH_URLS = (
    "https://1.1.1.1/dns-query?name={host}&type=A",
    "https://8.8.8.8/resolve?name={host}&type=A",
)
_FALLBACK_IPS = ("157.228.135.120",)
_DOH_TIMEOUT = 4
_resolved_ips: list[str] = []
_dns_patch_lock = threading.Lock()


def _doh_resolve(host: str) -> list[str]:
    """IPv4 addresses of a host via DNS-over-HTTPS; [] if that failed."""
    import urllib.request
    for url in _DOH_URLS:
        try:
            req = urllib.request.Request(
                url.format(host=host), headers={"Accept": "application/dns-json"}
            )
            with _direct_open(req, _DOH_TIMEOUT) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            ips = [
                str(a.get("data"))
                for a in data.get("Answer") or []
                if a.get("type") == 1 and a.get("data")
            ]
            if ips:
                return ips
        except Exception:
            continue
    return []


def _is_dns_failure(exc: BaseException) -> bool:
    import socket
    import urllib.error
    reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
    return isinstance(reason, (socket.gaierror, socket.timeout, TimeoutError))


def _direct_open(req, timeout: float):
    """Opens the request directly, ignoring the Windows/env system proxy.

    Proxy/VPN clients (v2rayN, Clash, corporate proxies) often leave ProxyEnable=1 in the
    Windows registry after they are closed; urllib then sends every request to a dead local
    port and activation fails with "no internet" even though the network works fine.
    """
    import urllib.request
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return opener.open(req, timeout=timeout)


def _system_open(req, timeout: float):
    """Opens the request through the system/env proxy (last resort, e.g. a corporate proxy)."""
    import urllib.request
    return urllib.request.urlopen(req, timeout=timeout)


def _open_with_ip(opener, req, timeout: float, ip: str):
    """Like opener(req), but resolves the license host to `ip` (broken DNS workaround)."""
    import socket
    orig_getaddrinfo = socket.getaddrinfo

    def patched(host, *args, **kwargs):
        if isinstance(host, str) and host.lower() == _LICENSE_HOST:
            host = ip
        return orig_getaddrinfo(host, *args, **kwargs)

    with _dns_patch_lock:
        socket.getaddrinfo = patched
        try:
            return opener(req, timeout=timeout)
        finally:
            socket.getaddrinfo = orig_getaddrinfo


def _license_urlopen(req, timeout: float):
    """urllib request to the license server that survives dead proxies, VPN clients and broken DNS.

    Order: direct connection (no proxy) -> direct to a DoH/known IP -> system proxy.
    An HTTPError from the server is always returned as is (the server did answer).
    """
    import urllib.error

    last_exc: Optional[BaseException] = None

    # 1) Direct connection, ignoring the system proxy.
    if not _resolved_ips:
        try:
            return _direct_open(req, timeout)
        except urllib.error.HTTPError:
            raise
        except Exception as exc:
            last_exc = exc

    # 2) Direct via an address from DoH / the fallback list (broken DNS or a stale resolved IP).
    ips = list(_resolved_ips) or _doh_resolve(_LICENSE_HOST) or list(_FALLBACK_IPS)
    for ip in ips:
        try:
            resp = _open_with_ip(_direct_open, req, timeout, ip)
        except urllib.error.HTTPError:
            # The server answered: the address is right, return the error as is.
            _resolved_ips[:] = [ip]
            raise
        except Exception as exc:
            last_exc = exc
            continue
        _resolved_ips[:] = [ip]
        return resp

    # 3) Last resort: the system/env proxy (a network that only works through a proxy).
    _resolved_ips.clear()
    try:
        return _system_open(req, timeout)
    except urllib.error.HTTPError:
        raise
    except Exception as exc:
        last_exc = exc

    if last_exc is not None:
        raise last_exc
    raise OSError("license server unreachable")



class Features:
    """Feature bitmask. Free = 0, Pro includes all the bits below."""
    WINDOWS_ASSISTANT = 0  # always available, not a flag
    UE_ACTORS = 1 << 0
    UE_BLUEPRINT = 1 << 1
    UE_CAMERA = 1 << 2
    UE_RECIPES = 1 << 3
    UE_ALL = UE_ACTORS | UE_BLUEPRINT | UE_CAMERA | UE_RECIPES

    PRO_ALL = UE_ALL


PRO_PURCHASE_URL = "https://pixie-ai.pro/#pricing"



@dataclass
class LicenseCheckResult:
    valid: bool
    expiry: Optional[str] = None
    features: int = 0
    reason: str = ""
    email: Optional[str] = None
    plan: Optional[str] = None

    def as_dict(self) -> dict:
        return {
            "valid": self.valid,
            "expiry": self.expiry,
            "features": self.features,
            "reason": self.reason,
            "email": self.email,
            "plan": self.plan,
        }


# ---------------------------------------------------------------------------
# Machine ID
# ---------------------------------------------------------------------------

def _get_machine_guid() -> str:
    """MachineGuid from HKLM\\SOFTWARE\\Microsoft\\Cryptography.

    Stable for a given Windows installation, reading it does not need admin
    rights. More reliable than a MAC address (does not change with VPN/Docker/WSL)
    and the disk serial (sometimes empty without admin rights).
    """
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography")
        value, _ = winreg.QueryValueEx(key, "MachineGuid")
        winreg.CloseKey(key)
        return str(value)
    except Exception:
        return ""


def _get_cpu_id() -> str:
    """Gets the processor ID (complements MachineGuid)."""
    try:
        proc = subprocess.run(
            ["wmic", "cpu", "get", "ProcessorId"],
            capture_output=True, text=True, timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        lines = [l.strip() for l in proc.stdout.splitlines() if l.strip() and "ProcessorId" not in l]
        if lines:
            return lines[0]
    except Exception:
        pass
    return platform.processor() or platform.machine() or "unknown-cpu"


def get_machine_id() -> str:
    """Stable Windows installation ID for license binding.

    Based on MachineGuid from HKLM (faking it needs admin rights,
    unlike a cache in HKCU). The CPU ID via wmic is no longer used:
    wmic is being removed from new Windows 11 builds, and the ID would "drift" after an OS
    update, breaking the bound key.

    If MachineGuid is unavailable: the old scheme (MachineGuid|CPU) with a cache in HKCU.
    """
    guid = _get_machine_guid()
    if guid:
        return hashlib.sha256(f"pixie-mid-v2|{guid}".encode("utf-8")).hexdigest()
    raw = f"{guid}|{_get_cpu_id()}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _xor_bytes(data: bytes, key: bytes) -> bytes:
    return bytes(b ^ key[i % len(key)] for i, b in enumerate(data))


def _registry_obfuscation_key() -> bytes:
    # Simple protection against casually viewing the value in the registry (not cryptographically strong,
    # and it does not need to be: the real protection is the RSA signature of the key itself).
    return hashlib.sha256(b"pixie-registry-guard").digest()


def save_machine_id_to_registry(machine_id: str) -> None:
    try:
        import winreg
        key = winreg.CreateKey(winreg.HKEY_CURRENT_USER, REGISTRY_PATH)
        obf = base64.b64encode(_xor_bytes(machine_id.encode("utf-8"), _registry_obfuscation_key())).decode("ascii")
        winreg.SetValueEx(key, "MachineIdObf", 0, winreg.REG_SZ, obf)
        winreg.CloseKey(key)
    except Exception:
        pass


def load_machine_id_from_registry() -> Optional[str]:
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, REGISTRY_PATH)
        obf, _ = winreg.QueryValueEx(key, "MachineIdObf")
        winreg.CloseKey(key)
        raw = _xor_bytes(base64.b64decode(obf), _registry_obfuscation_key())
        return raw.decode("utf-8")
    except Exception:
        return None


_MACHINE_ID_MEMO: Optional[str] = None


def ensure_machine_id() -> str:
    """Returns the machine_id (computed once per process).

    The value is always taken from MachineGuid, not from the HKCU cache: otherwise
    it would be enough to copy the registry value from the "paid" PC to make
    a bound key work on someone else's. The HKCU cache is used only as a
    fallback when MachineGuid could not be read.
    """
    global _MACHINE_ID_MEMO
    if _MACHINE_ID_MEMO:
        return _MACHINE_ID_MEMO
    if _get_machine_guid():
        mid = get_machine_id()
    else:
        mid = load_machine_id_from_registry() or get_machine_id()
        save_machine_id_to_registry(mid)
    _MACHINE_ID_MEMO = mid
    return mid


# ---------------------------------------------------------------------------
# RSA verify
# ---------------------------------------------------------------------------

def _b64url_decode(s: str) -> bytes:
    padding_needed = (-len(s)) % 4
    return base64.urlsafe_b64decode(s + ("=" * padding_needed))


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _load_public_key():
    if not _CRYPTO_AVAILABLE:
        raise RuntimeError("Пакет 'cryptography' не установлен. pip install cryptography")
    pem = PUBLIC_KEY_PEM
    if not _is_frozen():
        # Only for development from source (see the comment at PUBLIC_KEY_PEM).
        pem_path = Path(__file__).resolve().parent / "public_key.pem"
        if pem_path.exists():
            pem = pem_path.read_text(encoding="utf-8")
    return serialization.load_pem_public_key(pem.encode("utf-8"))


def _parse_iso(dt_str: str) -> datetime:
    dt_str = dt_str.strip()
    if dt_str.endswith("Z"):
        dt_str = dt_str[:-1] + "+00:00"
    return datetime.fromisoformat(dt_str)


REASON_NOT_ACTIVATED = "Ключ ещё не активирован на этом устройстве"


def verify_license(key: str, machine_id: Optional[str] = None,
                   require_binding: bool = False) -> LicenseCheckResult:
    """Checks a license key: signature, expiry, machine_id.

    require_binding=True: the key must be bound to machine_id (this is how the
    Pro status is checked). An unbound key (from the email/success.html) is only good as
    input for activation, see apply_license_key/_activate_online.

    Returns LicenseCheckResult(valid, expiry, features, reason).
    Does not touch the network: the whole check is fully local.
    """
    key = normalize_license_key(key)
    if not key:
        return LicenseCheckResult(valid=False, reason="Ключ не указан")

    if not _CRYPTO_AVAILABLE:
        return LicenseCheckResult(valid=False, reason="Модуль cryptography не установлен")

    try:
        payload_part, sig_part = key.split(".", 1)
    except ValueError:
        return LicenseCheckResult(valid=False, reason="Некорректный формат ключа")

    try:
        payload_bytes = _b64url_decode(payload_part)
        signature = _b64url_decode(sig_part)
    except Exception:
        return LicenseCheckResult(valid=False, reason="Не удалось декодировать ключ")

    try:
        public_key = _load_public_key()
        public_key.verify(
            signature,
            payload_bytes,
            padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.MAX_LENGTH),
            hashes.SHA256(),
        )
    except InvalidSignature:
        return LicenseCheckResult(valid=False, reason="Неверная подпись ключа")
    except Exception as exc:
        return LicenseCheckResult(valid=False, reason=f"Ошибка проверки подписи: {exc}")

    try:
        payload = json.loads(payload_bytes.decode("utf-8"))
    except Exception:
        return LicenseCheckResult(valid=False, reason="Повреждённые данные ключа")

    expiry_str = payload.get("expiry")
    try:
        expiry_dt = _parse_iso(expiry_str) if expiry_str else None
    except Exception:
        expiry_dt = None

    if expiry_dt and expiry_dt < datetime.now(timezone.utc):
        return LicenseCheckResult(
            valid=False, expiry=expiry_str, features=payload.get("features", 0),
            reason="Срок действия лицензии истёк", email=payload.get("email"), plan=payload.get("plan"),
        )

    bound_machine = payload.get("machine_id")
    if bound_machine and bound_machine != (machine_id or ""):
        return LicenseCheckResult(
            valid=False, expiry=expiry_str, features=payload.get("features", 0),
            reason="Лицензия привязана к другому устройству", email=payload.get("email"), plan=payload.get("plan"),
        )
    if require_binding and not bound_machine:
        return LicenseCheckResult(
            valid=False, expiry=expiry_str, features=payload.get("features", 0),
            reason=REASON_NOT_ACTIVATED, email=payload.get("email"), plan=payload.get("plan"),
        )

    return LicenseCheckResult(
        valid=True,
        expiry=expiry_str,
        features=int(payload.get("features", 0)),
        reason="OK",
        email=payload.get("email"),
        plan=payload.get("plan"),
    )


def sign_license_payload(payload: dict, private_key) -> str:
    """Used by the license GENERATOR (VPS), not by the app itself.

    Kept here for convenient local testing (see gen_keys.py).
    """
    if not _CRYPTO_AVAILABLE:
        raise RuntimeError("Пакет 'cryptography' не установлен")
    payload_bytes = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    signature = private_key.sign(
        payload_bytes,
        padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.MAX_LENGTH),
        hashes.SHA256(),
    )
    return f"{_b64url_encode(payload_bytes)}.{_b64url_encode(signature)}"


# ---------------------------------------------------------------------------
# Pro status cache (24 hours) + apply/persist license_key
# ---------------------------------------------------------------------------

def _read_state() -> dict:
    if LICENSE_STATE_PATH.exists():
        try:
            return json.loads(LICENSE_STATE_PATH.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def _write_state(state: dict) -> None:
    try:
        LICENSE_STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def _current_license_key() -> str:
    """Reads license_key from config.json (without a circular import of config_loader)."""
    cfg_path = BASE_DIR / "config.json"
    if cfg_path.exists():
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
            return normalize_license_key(data.get("license_key") or "")
        except Exception:
            return ""
    return ""


# Fresh keys received from /license/validate after a subscription renewal:
# {old key: new key}. Applied in _evaluate (_apply_refreshed_key).
_PENDING_REFRESH: dict[str, str] = {}
# When we last tried to refresh an expired key (no more than once every 10 minutes).
_EXPIRED_REFRESH_TRIED: dict[str, float] = {}
EXPIRED_REFRESH_INTERVAL = 10 * 60
# When the daily revocation check last failed (no network, server blocked). Without the pause EVERY Unreal command
# waited for all the connection attempts again, up to ~20 s each.
_REVOCATION_FAILED: dict[str, float] = {}
REVOCATION_RETRY_SEC = 15 * 60
REASON_EXPIRED = "Срок действия лицензии истёк"


def _online_validate(key: str) -> Optional[dict]:
    """POST /license/validate. The server's response (dict), or None on a network failure.

    The key is sent in the JSON body of the POST request, not in the URL, so it does not
    show up in CDN/proxy logs. If the subscription was renewed, the response contains
    "license_key": a reissued key with the new expiry.
    """
    try:
        import urllib.request
        key = normalize_license_key(key)
        req = urllib.request.Request(
            f"{LICENSE_API_BASE}/license/validate",
            data=json.dumps({"key": key}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with _license_urlopen(req, timeout=ONLINE_CHECK_TIMEOUT) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _check_revocation_detail(key: str) -> Optional[tuple[bool, str]]:
    """Best-effort revocation check on the server. Returns:
        (True, reason): the server explicitly said the key is revoked/invalid
        (False, ""):    the server confirmed it is valid
        None:           network unavailable / error (fail-open: the local
                        RSA check and the last known status remain)

    Called no more than once every 24 hours (see _revocation_reason), so it does not
    get in the way of offline work. A reissued key from the response is stashed in
    _PENDING_REFRESH and applied in _evaluate.
    """
    data = _online_validate(key)
    if data is None:
        return None
    fresh = str(data.get("license_key") or "").strip()
    if fresh and fresh != key:
        _PENDING_REFRESH[key] = fresh
    revoked = not bool(data.get("valid", True))
    reason = str(data.get("reason") or "").strip() if revoked else ""
    if revoked and _is_unknown_key_reason(reason):
        # The key is signed with our private key (the local RSA check passed), so it was issued
        # by us. "Not found in the database" means the server lost the row (a restored/re-seeded
        # DB or an out-of-band key), not that the license was revoked. Keep the local status:
        # real revocations come back as "отозван" / "перенесён" / "истёк".
        _log(f"validate: server does not know the key ({reason}); keeping the local status")
        return False, ""
    return revoked, reason


def _is_unknown_key_reason(reason: str) -> bool:
    """True for the server's "Ключ не найден в базе" answer (unknown key, not a revocation)."""
    text = (reason or "").lower()
    return "не найден" in text or "not found" in text


def _apply_refreshed_key(old_key: str, new_key: str, machine_id: str) -> Optional[LicenseCheckResult]:
    """Accepts a key reissued by the server only if it passes the local
    check (signed with our public key, bound to this PC, not expired) and
    is valid at least as long as the old one. Saves it to config.json."""
    new_key = normalize_license_key(new_key)
    new_result = verify_license(new_key, machine_id, require_binding=True)
    if not new_result.valid:
        return None
    old_expiry = verify_license(old_key, machine_id).expiry
    try:
        if old_expiry and new_result.expiry and _parse_iso(new_result.expiry) < _parse_iso(old_expiry):
            return None
    except Exception:
        return None
    try:
        _save_license_key(new_key)
    except Exception:
        return None
    return new_result


def _activate_online(key: str, machine_id: str) -> tuple[Optional[str], str]:
    """First activation: the server binds the key to machine_id and returns
    the bound key (same payload + machine_id, signed by the server).

    Returns (bound_key, "") on success or (None, reason) on error.
    """
    import urllib.error
    import urllib.request
    key = normalize_license_key(key)
    req = urllib.request.Request(
        f"{LICENSE_API_BASE}/license/activate",
        data=json.dumps({"key": key, "machine_id": machine_id}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with _license_urlopen(req, timeout=ACTIVATION_TIMEOUT) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        try:
            data = json.loads(raw)
        except ValueError:
            _log(f"activate: unexpected reply from the server ({raw[:120]!r})")
            return None, REASON_SERVER_ERROR
        bound = normalize_license_key(data.get("license_key") if isinstance(data, dict) else "")
        if not bound:
            return None, "Сервер активации вернул пустой ответ"
        return bound, ""
    except urllib.error.HTTPError as exc:
        detail = _http_error_detail(exc)
        _log(f"activate: HTTP {exc.code} {detail!r}")
        if exc.code == 404:
            # The server does not know this key: usually a test/old key, or an incomplete copy.
            return None, REASON_KEY_NOT_FOUND
        return None, detail or f"Ошибка активации (HTTP {exc.code})"
    except Exception as exc:
        _log(f"activate: {type(exc).__name__}: {exc}")
        return None, REASON_NEED_INTERNET


def _http_error_detail(exc) -> str:
    """The "detail" field of a FastAPI error response as plain text ('' when there is none)."""
    try:
        payload = json.loads(exc.read().decode("utf-8", errors="replace"))
    except Exception:
        return ""
    detail = payload.get("detail") if isinstance(payload, dict) else payload
    if isinstance(detail, list) and detail:
        detail = detail[0]
    if isinstance(detail, dict):
        detail = detail.get("msg") or detail.get("message") or ""
    return str(detail or "").strip()


def _key_fingerprint(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:32]


def _revocation_reason(key: str, allow_network: bool, force: bool = False) -> Optional[str]:
    """The key's revocation reason, or None if the key is not revoked (as far as we know).

    The cache stores ONLY the result of the online revocation check (once every 24 hours), not
    the final Pro status: signature/expiry/binding are checked again on every
    call. So editing pixie_license_state.json no longer grants Pro: at
    worst it only postpones the revocation check.
    """
    fp = _key_fingerprint(key)
    state = _read_state()
    same = state.get("key_fp") == fp
    known_reason = (state.get("reason") or "Лицензия отозвана") if same and state.get("revoked") else None

    now = time.time()
    try:
        checked_at = float(state.get("checked_at", 0) or 0)
    except (TypeError, ValueError):
        checked_at = 0.0
    # A checked_at "from the future" counts as stale, not as forever fresh.
    fresh = same and 0 <= now - checked_at < CACHE_TTL_SECONDS
    if not allow_network or (fresh and not force):
        return known_reason

    if not force and 0 <= time.monotonic() - _REVOCATION_FAILED.get(fp, float("-inf")) < REVOCATION_RETRY_SEC:
        return known_reason
    detail = _check_revocation_detail(key)
    if detail is None:  # network unavailable: stay on the last known status
        _REVOCATION_FAILED[fp] = time.monotonic()
        return known_reason
    _REVOCATION_FAILED.pop(fp, None)
    revoked, reason = detail
    _write_state({"key_fp": fp, "revoked": revoked, "reason": reason, "checked_at": now})
    return (reason or "Лицензия отозвана") if revoked else None


def _save_license_key(key: str, config_path: Optional[Path] = None) -> None:
    from config_loader import config_transaction
    cfg_path = config_path or (BASE_DIR / "config.json")
    with config_transaction(cfg_path):
        _save_license_key_locked(key,cfg_path)


def _save_license_key_locked(key: str, cfg_path: Path) -> None:
    data = {}
    if cfg_path.exists():
        # A file that is busy for a moment is not an empty one: every setting and the Gemini key used to be replaced
        # by the licence key alone. OSError goes to the caller: nothing is written then.
        for attempt in range(10):
            try:
                raw = cfg_path.read_text(encoding="utf-8-sig")
                break
            except OSError:
                if attempt == 9:
                    raise
                time.sleep(0.05)
        try:
            data = json.loads(raw)
        except ValueError:
            data = None
        if not isinstance(data, dict):
            cfg_path.with_name(cfg_path.name + ".broken").write_text(raw, encoding="utf-8")
            data = {}
    data["license_key"] = normalize_license_key(key)
    tmp = cfg_path.with_name(f"{cfg_path.name}.{os.getpid()}-lic.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    for attempt in range(10):
        try:
            os.replace(tmp, cfg_path)      # atomic: the running Pixie never reads half a file
            return
        except PermissionError:
            if attempt == 9:
                tmp.unlink(missing_ok=True)
                raise
            time.sleep(0.05)


def current_license_key() -> str:
    """The key saved in config.json (bound, after activation)."""
    return _current_license_key()


# Keys for which this process has already tried auto-activation (so the server is not spammed
# on every UE tool call if activation failed).
_AUTO_ACTIVATE_TRIED: set[str] = set()


def _evaluate(allow_network: bool, force: bool = False, key: Optional[str] = None) -> LicenseCheckResult:
    key = normalize_license_key(key if key is not None else _current_license_key())
    if not key:
        return LicenseCheckResult(valid=False, reason="Лицензия не активирована")

    machine_id = ensure_machine_id()
    result = verify_license(key, machine_id, require_binding=True)

    if (not result.valid and result.reason == REASON_NOT_ACTIVATED
            and allow_network and key not in _AUTO_ACTIVATE_TRIED):
        # An unbound key got into config.json without the Activate button (pasted
        # by hand or left over from an older version): try to activate it once.
        _AUTO_ACTIVATE_TRIED.add(key)
        bound, _err = _activate_online(key, machine_id)
        if bound:
            bound_result = verify_license(bound, machine_id, require_binding=True)
            if bound_result.valid:
                try:
                    _save_license_key(bound)
                except OSError as exc:       # valid now; the server returns the same key on the next start
                    _log(f"auto-activate: could not save the key: {exc}")
                key, result = bound, bound_result

    if (not result.valid and result.reason == REASON_EXPIRED and allow_network
            and time.time() - _EXPIRED_REFRESH_TRIED.get(key, 0.0) >= EXPIRED_REFRESH_INTERVAL):
        # The old key has expired: maybe the subscription was already renewed and the server
        # reissued the key. Ask the server (no more than once every 10 minutes).
        _EXPIRED_REFRESH_TRIED[key] = time.time()
        data = _online_validate(key)
        fresh = str((data or {}).get("license_key") or "").strip()
        if data and data.get("valid") and fresh and fresh != key:
            refreshed = _apply_refreshed_key(key, fresh, machine_id)
            if refreshed is not None:
                key, result = fresh, refreshed

    if result.valid:
        reason = _revocation_reason(key, allow_network=allow_network, force=force)
        fresh = _PENDING_REFRESH.pop(key, "")
        if not reason and fresh:
            refreshed = _apply_refreshed_key(key, fresh, machine_id)
            if refreshed is not None:
                # The new key was checked locally; the server has just confirmed the license.
                _write_state({"key_fp": _key_fingerprint(fresh), "revoked": False, "reason": "",
                              "checked_at": time.time()})
                key, result = fresh, refreshed
        if reason:
            result = LicenseCheckResult(
                valid=False, expiry=result.expiry, features=result.features,
                reason=reason, email=result.email, plan=result.plan,
            )
    return result


def is_pro_active(force_recheck: bool = False) -> bool:
    """True if Pro is active on this device.

    Every call re-checks locally (no network): the RSA signature with the embedded
    public key, the expiry and the key's binding to this machine_id.
    Once every 24 hours: a best-effort online revocation check (fail-open without network).
    """
    return _evaluate(allow_network=True, force=force_recheck).valid


def get_license_status() -> LicenseCheckResult:
    """Detailed status for the UI. Does not go to the network (uses the revocation check cache)."""
    return _evaluate(allow_network=False)


def apply_license_key(key: str, config_path: Optional[Path] = None) -> LicenseCheckResult:
    """Activates the key on this device and saves it to config.json.

    A key from the email/success.html is not bound to hardware: it is sent to the server
    together with machine_id, and the bound key is what gets saved to config.json.
    An invalid key is not saved (it does not overwrite a working one).
    """
    key = normalize_license_key(key)
    machine_id = ensure_machine_id()
    result = verify_license(key, machine_id)
    if not result.valid:
        return result

    if verify_license(key, machine_id, require_binding=True).reason == REASON_NOT_ACTIVATED:
        bound, err = _activate_online(key, machine_id)
        if not bound:
            return LicenseCheckResult(
                valid=False, expiry=result.expiry, features=result.features,
                reason=err, email=result.email, plan=result.plan,
            )
        result = verify_license(bound, machine_id, require_binding=True)
        if not result.valid:
            return result
        key = bound

    _save_license_key(key, config_path)
    return _evaluate(allow_network=True, force=True, key=key)


def is_pro_active_result(force_recheck: bool = False) -> LicenseCheckResult:
    return _evaluate(allow_network=True, force=force_recheck)


def parse_pixie_uri(uri: str) -> Optional[str]:
    """Extracts the license key from a link like pixie://license/<KEY>."""
    prefix = "pixie://license/"
    if uri.startswith(prefix):
        return uri[len(prefix):].strip()
    return None


def try_apply_from_argv(argv: list[str]) -> Optional[LicenseCheckResult]:
    """Checks sys.argv for pixie://license/... and applies the key if found."""
    for arg in argv[1:]:
        key = parse_pixie_uri(arg)
        if key:
            try:
                return apply_license_key(key)
            except Exception as exc:         # runs while Pixie starts: a busy config.json must not stop the program
                _log(f"pixie:// link: {type(exc).__name__}: {exc}")
                return LicenseCheckResult(valid=False, reason=str(exc))
    return None


# ---------------------------------------------------------------------------
# Free/Pro guard
# ---------------------------------------------------------------------------

def requires_pro(feature_message: str = "UE-функции") -> Callable:
    """Decorator for tool functions: blocks execution without an active Pro."""
    def decorator(func: Callable) -> Callable:
        @wraps(func)
        def wrapper(*args, **kwargs):
            if not is_pro_active():
                return (
                    f"❌ {feature_message} доступны только в Pixie Pro. "
                    f"Купить подписку: {PRO_PURCHASE_URL}"
                )
            return func(*args, **kwargs)
        return wrapper
    return decorator


def pro_guard_message() -> str:
    return f"❌ Доступно только в Pixie Pro. Купить: {PRO_PURCHASE_URL}"


# ---------------------------------------------------------------------------
# AES-GCM encryption of recipes (the key is derived from license_key)
# ---------------------------------------------------------------------------

def _recipe_key(license_key: str) -> bytes:
    return hashlib.sha256((license_key + "recipes").encode("utf-8")).digest()


def encrypt_recipe(data: bytes, license_key: str) -> bytes:
    if not _CRYPTO_AVAILABLE:
        raise RuntimeError("Пакет 'cryptography' не установлен")
    key = _recipe_key(license_key)
    aesgcm = AESGCM(key)
    nonce = os.urandom(12)
    ct = aesgcm.encrypt(nonce, data, None)
    return nonce + ct


def decrypt_recipe(data: bytes, license_key: str) -> bytes:
    if not _CRYPTO_AVAILABLE:
        raise RuntimeError("Пакет 'cryptography' не установлен")
    key = _recipe_key(license_key)
    aesgcm = AESGCM(key)
    nonce, ct = data[:12], data[12:]
    return aesgcm.decrypt(nonce, ct, None)


if __name__ == "__main__":
    # A bit of diagnostics when run directly: python licensing.py
    print("Machine ID:", ensure_machine_id())
    status = get_license_status()
    print("License status:", status.as_dict())
