"""
licensing.py — локальная проверка и управление лицензиями Pixie Pro.

Формат ключа (JWT-подобный, но проще):
    base64url(payload_json) + "." + base64url(signature)

payload_json:
    {
        "user_id": str,
        "email": str,
        "plan": "monthly" | "yearly" | "lifetime",
        "issued_at": "YYYY-MM-DDTHH:MM:SSZ",
        "expiry": "YYYY-MM-DDTHH:MM:SSZ",
        "features": int,       # bitmask (см. Features)
        "machine_id": str|None # если None — ключ не привязан к железу
    }

Привязка к устройству (v1.3): сервер выдаёт непривязанный ключ (machine_id=None).
При активации клиент отправляет его на POST /license/activate вместе со своим
machine_id и получает привязанный ключ — его и хранит в config.json. Pro
считается активным только для ключа, привязанного к ЭТОМУ устройству.

Подпись — RSA-PSS (SHA256) приватным ключом (хранится только на VPS/офлайн).
В .exe встраивается только публичный ключ (см. PUBLIC_KEY_PEM ниже).

ВАЖНО: приватный ключ НИКОГДА не должен попадать в репозиторий/exe.
Используйте gen_keys.py для генерации пары один раз, храните
private_key.pem в безопасном месте (VPS/менеджер паролей), а
public_key.pem вставьте сюда (или подгружайте из файла рядом).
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
except ImportError:  # pragma: no cover - позволяет модулю импортироваться без cryptography
    _CRYPTO_AVAILABLE = False


# ---------------------------------------------------------------------------
# Пути / базовая директория (совместимо с Nuitka --onefile / --standalone)
# ---------------------------------------------------------------------------

def get_base_dir() -> Path:
    """Возвращает папку, где реально лежит .exe (или скрипт при разработке).

    В Nuitka/PyInstaller --onefile режиме __file__ указывает на временную
    распакованную папку, а не туда, где лежит сам .exe. Поэтому для путей,
    которые должны быть "рядом с программой" (config.json, лицензия,
    рецепты), нужно ориентироваться на sys.executable в frozen-режиме.

    Стратегия определения (в порядке приоритета):
      1. PyInstaller: hasattr(sys, '_MEIPASS') — используем sys.executable
      2. PyInstaller --onedir / Nuitka --standalone: sys.frozen + sys.executable
      3. Nuitka --onefile: sys.frozen + sys.executable
      4. Разработка (python main.py): sys.frozen = False, используем __file__
    """
    # PyInstaller: sys._MEIPASS указывает на временную папку распаковки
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

# Публичный ключ (RSA, 2048 бит) — безопасно хранить в .exe/репозитории.
# Соответствует private_key.pem, развёрнутому на VPS (api.pixie-ai.pro) для
# подписи выдаваемых лицензий. В собранном .exe используется ТОЛЬКО это
# встроенное значение: файл public_key.pem рядом с программой игнорируется,
# иначе пользователь мог бы подложить свой ключ и подписывать себе лицензии.
# При запуске из исходников (разработка) файл public_key.pem рядом с
# licensing.py по-прежнему имеет приоритет — для тестов с локальной парой ключей.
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
CACHE_TTL_SECONDS = 24 * 60 * 60  # 24 часа

# Базовый URL сервера лицензий (VPS). Используется для разовой активации ключа
# (привязка к устройству) и best-effort проверки отзыва раз в 24 часа — вся
# остальная проверка (подпись/срок/machine_id) локальная и работает без интернета.
LICENSE_API_BASE = "https://api.pixie-ai.pro"
ONLINE_CHECK_TIMEOUT = 4  # секунд
ACTIVATION_TIMEOUT = 10   # секунд — первая активация (разовая, пользователь ждёт ответа)

# Запасное определение адреса сервера лицензий. У части пользователей DNS
# роутера/провайдера не отвечает на зону pixie-ai.pro — тогда спрашиваем адрес
# через DNS-over-HTTPS (Cloudflare, Google), а в крайнем случае берём известный
# IP. Безопасность не страдает: TLS-сертификат всё равно проверяется по имени
# хоста (SNI), подменить сервер через этот путь нельзя.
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
    """IPv4-адреса хоста через DNS-over-HTTPS; [] если не вышло."""
    import urllib.request
    for url in _DOH_URLS:
        try:
            req = urllib.request.Request(
                url.format(host=host), headers={"Accept": "application/dns-json"}
            )
            with urllib.request.urlopen(req, timeout=_DOH_TIMEOUT) as resp:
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


def _license_urlopen(req, timeout: float):
    """urllib.request.urlopen для сервера лицензий с обходом сломанного DNS.

    Сначала обычный запрос. Если имя хоста не определилось (или DNS завис по
    таймауту), повторяем запрос, подставив адрес из DoH/запасного списка.
    """
    import socket
    import urllib.error
    import urllib.request

    if not _resolved_ips:
        try:
            return urllib.request.urlopen(req, timeout=timeout)
        except Exception as exc:
            if not _is_dns_failure(exc):
                raise
            first_exc = exc
    else:
        first_exc = None

    ips = _resolved_ips or _doh_resolve(_LICENSE_HOST) or list(_FALLBACK_IPS)
    orig_getaddrinfo = socket.getaddrinfo

    last_exc: Optional[BaseException] = first_exc
    for ip in ips:
        def patched(host, *args, _ip=ip, **kwargs):
            if isinstance(host, str) and host.lower() == _LICENSE_HOST:
                host = _ip
            return orig_getaddrinfo(host, *args, **kwargs)

        with _dns_patch_lock:
            socket.getaddrinfo = patched
            try:
                resp = urllib.request.urlopen(req, timeout=timeout)
            except urllib.error.HTTPError:
                # Сервер ответил — адрес верный, ошибку отдаём как есть.
                _resolved_ips[:] = [ip]
                raise
            except Exception as exc:
                last_exc = exc
                continue
            finally:
                socket.getaddrinfo = orig_getaddrinfo
        _resolved_ips[:] = [ip]
        return resp
    if last_exc is not None:
        raise last_exc
    raise OSError("license server unreachable")



class Features:
    """Битовая маска фич. Free = 0, Pro включает все биты ниже."""
    WINDOWS_ASSISTANT = 0  # всегда доступно, не флаг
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
    """MachineGuid из HKLM\\SOFTWARE\\Microsoft\\Cryptography.

    Стабилен для конкретной установки Windows, не требует прав администратора
    для чтения. Более надёжен, чем MAC-адрес (не меняется при VPN/Docker/WSL)
    и серийник диска (иногда пустой без прав администратора).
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
    """Получает идентификатор процессора (дополняет MachineGuid)."""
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
    """Стабильный ID установки Windows для привязки лицензии.

    Основа — MachineGuid из HKLM (чтобы подделать, нужны права администратора,
    в отличие от кеша в HKCU). CPU ID через wmic больше не используется:
    wmic удаляется из новых сборок Windows 11, и ID «уплыл» бы после обновления
    ОС, сломав привязанный ключ.

    Если MachineGuid недоступен — старая схема (MachineGuid|CPU) с кешем в HKCU.
    """
    guid = _get_machine_guid()
    if guid:
        return hashlib.sha256(f"pixie-mid-v2|{guid}".encode("utf-8")).hexdigest()
    raw = f"{guid}|{_get_cpu_id()}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _xor_bytes(data: bytes, key: bytes) -> bytes:
    return bytes(b ^ key[i % len(key)] for i, b in enumerate(data))


def _registry_obfuscation_key() -> bytes:
    # Простая защита от казуального просмотра значения в реестре (не криптостойкая,
    # и не должна быть таковой — реальная защита лежит в RSA-подписи самого ключа).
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
    """Возвращает machine_id (вычисляется один раз за процесс).

    Значение всегда берётся из MachineGuid, а не из кеша в HKCU: иначе
    достаточно было бы скопировать значение реестра с «купленного» ПК, чтобы
    привязанный ключ заработал на чужом. Кеш HKCU используется только как
    фолбэк, когда MachineGuid прочитать не удалось.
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
        # Только для разработки из исходников (см. комментарий у PUBLIC_KEY_PEM).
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
    """Проверяет лицензионный ключ: подпись, срок действия, machine_id.

    require_binding=True — ключ обязан быть привязан к machine_id (так проверяется
    Pro-статус). Непривязанный ключ (из письма/success.html) годится только как
    вход для активации — см. apply_license_key/_activate_online.

    Возвращает LicenseCheckResult(valid, expiry, features, reason).
    Не обращается в сеть — вся проверка полностью локальная.
    """
    if not key or not key.strip():
        return LicenseCheckResult(valid=False, reason="Ключ не указан")

    if not _CRYPTO_AVAILABLE:
        return LicenseCheckResult(valid=False, reason="Модуль cryptography не установлен")

    try:
        payload_part, sig_part = key.strip().split(".", 1)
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
    """Используется ГЕНЕРАТОРОМ лицензий (VPS), не самим приложением.

    Оставлено здесь для удобства тестирования локально (см. gen_keys.py).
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
# Кеш статуса Pro (24 часа) + apply/persist license_key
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
    """Читает license_key из config.json (без циклического импорта config_loader)."""
    cfg_path = BASE_DIR / "config.json"
    if cfg_path.exists():
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
            return (data.get("license_key") or "").strip()
        except Exception:
            return ""
    return ""


# Свежие ключи, полученные от /license/validate после продления подписки:
# {старый ключ: новый ключ}. Применяются в _evaluate (_apply_refreshed_key).
_PENDING_REFRESH: dict[str, str] = {}
# Когда в последний раз пытались обновить истёкший ключ (не чаще раза в 10 минут).
_EXPIRED_REFRESH_TRIED: dict[str, float] = {}
EXPIRED_REFRESH_INTERVAL = 10 * 60
REASON_EXPIRED = "Срок действия лицензии истёк"


def _online_validate(key: str) -> Optional[dict]:
    """POST /license/validate. Ответ сервера (dict) или None при сбое сети.

    Ключ передаётся в JSON-теле POST-запроса, а не в URL, чтобы не светить
    его в логах CDN/прокси. Если подписка продлена, ответ содержит
    "license_key" — перевыпущенный ключ с новым сроком.
    """
    try:
        import urllib.request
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
    """Best-effort проверка отзыва ключа на сервере. Возвращает:
        (True, reason) — сервер явно сказал, что ключ отозван/невалиден
        (False, "")    — сервер подтвердил валидность
        None           — сеть недоступна / ошибка (fail-open: остаётся
                         локальная RSA-проверка и последний известный статус)

    Вызывается не чаще раза в 24 часа (см. _revocation_reason), поэтому не
    мешает офлайн-работе. Перевыпущенный ключ из ответа откладывается в
    _PENDING_REFRESH и применяется в _evaluate.
    """
    data = _online_validate(key)
    if data is None:
        return None
    fresh = str(data.get("license_key") or "").strip()
    if fresh and fresh != key:
        _PENDING_REFRESH[key] = fresh
    revoked = not bool(data.get("valid", True))
    return revoked, (str(data.get("reason") or "") if revoked else "")


def _apply_refreshed_key(old_key: str, new_key: str, machine_id: str) -> Optional[LicenseCheckResult]:
    """Принимает перевыпущенный сервером ключ, только если он проходит локальную
    проверку (подпись нашим публичным ключом, привязка к этому ПК, не истёк) и
    действует не меньше старого. Сохраняет его в config.json."""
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
    """Первая активация: сервер привязывает ключ к machine_id и возвращает
    привязанный ключ (тот же payload + machine_id, подписан сервером).

    Возвращает (bound_key, "") при успехе или (None, причина) при ошибке.
    """
    import urllib.error
    import urllib.request
    req = urllib.request.Request(
        f"{LICENSE_API_BASE}/license/activate",
        data=json.dumps({"key": key, "machine_id": machine_id}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with _license_urlopen(req, timeout=ACTIVATION_TIMEOUT) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        bound = str(data.get("license_key") or "").strip()
        if not bound:
            return None, "Сервер активации вернул пустой ответ"
        return bound, ""
    except urllib.error.HTTPError as exc:
        try:
            detail = json.loads(exc.read().decode("utf-8")).get("detail")
        except Exception:
            detail = None
        return None, str(detail or f"Ошибка активации (HTTP {exc.code})")
    except Exception:
        return None, "Для первой активации нужен интернет. Проверьте подключение и попробуйте снова."


def _key_fingerprint(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:32]


def _revocation_reason(key: str, allow_network: bool, force: bool = False) -> Optional[str]:
    """Причина отзыва ключа или None, если ключ не отозван (насколько известно).

    Кеш хранит ТОЛЬКО результат онлайн-проверки отзыва (раз в 24 часа), а не
    итоговый Pro-статус: подпись/срок/привязка проверяются заново при каждом
    вызове. Поэтому правка pixie_license_state.json больше не даёт Pro — в
    худшем случае она лишь откладывает проверку отзыва.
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
    # checked_at «из будущего» считаем протухшим, а не вечно свежим.
    fresh = same and 0 <= now - checked_at < CACHE_TTL_SECONDS
    if not allow_network or (fresh and not force):
        return known_reason

    detail = _check_revocation_detail(key)
    if detail is None:  # сеть недоступна — остаёмся на последнем известном статусе
        return known_reason
    revoked, reason = detail
    _write_state({"key_fp": fp, "revoked": revoked, "reason": reason, "checked_at": now})
    return (reason or "Лицензия отозвана") if revoked else None


def _save_license_key(key: str, config_path: Optional[Path] = None) -> None:
    cfg_path = config_path or (BASE_DIR / "config.json")
    data = {}
    if cfg_path.exists():
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    data["license_key"] = key.strip()
    cfg_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def current_license_key() -> str:
    """Ключ, сохранённый в config.json (после активации — привязанный)."""
    return _current_license_key()


# Ключи, для которых в этом процессе уже пробовали автоактивацию (без спама сервера
# на каждом вызове UE-инструмента, если активация не удалась).
_AUTO_ACTIVATE_TRIED: set[str] = set()


def _evaluate(allow_network: bool, force: bool = False, key: Optional[str] = None) -> LicenseCheckResult:
    key = (key if key is not None else _current_license_key()).strip()
    if not key:
        return LicenseCheckResult(valid=False, reason="Лицензия не активирована")

    machine_id = ensure_machine_id()
    result = verify_license(key, machine_id, require_binding=True)

    if (not result.valid and result.reason == REASON_NOT_ACTIVATED
            and allow_network and key not in _AUTO_ACTIVATE_TRIED):
        # Непривязанный ключ попал в config.json мимо кнопки Activate (вставлен
        # вручную или остался от прошлой версии) — один раз пробуем активировать.
        _AUTO_ACTIVATE_TRIED.add(key)
        bound, _err = _activate_online(key, machine_id)
        if bound:
            bound_result = verify_license(bound, machine_id, require_binding=True)
            if bound_result.valid:
                _save_license_key(bound)
                key, result = bound, bound_result

    if (not result.valid and result.reason == REASON_EXPIRED and allow_network
            and time.time() - _EXPIRED_REFRESH_TRIED.get(key, 0.0) >= EXPIRED_REFRESH_INTERVAL):
        # Срок старого ключа вышел — возможно, подписка уже продлена и сервер
        # перевыпустил ключ. Спрашиваем сервер (не чаще раза в 10 минут).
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
                # Новый ключ проверен локально; сервер только что подтвердил лицензию.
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
    """True, если Pro активен на этом устройстве.

    Каждый вызов заново проверяет локально (без сети): RSA-подпись встроенным
    публичным ключом, срок действия и привязку ключа к этому machine_id.
    Раз в 24 часа — best-effort онлайн-проверка отзыва (fail-open при отсутствии сети).
    """
    return _evaluate(allow_network=True, force=force_recheck).valid


def get_license_status() -> LicenseCheckResult:
    """Подробный статус для UI. В сеть не ходит (использует кеш проверки отзыва)."""
    return _evaluate(allow_network=False)


def apply_license_key(key: str, config_path: Optional[Path] = None) -> LicenseCheckResult:
    """Активирует ключ на этом устройстве и сохраняет его в config.json.

    Ключ из письма/success.html не привязан к железу: он отправляется на сервер
    вместе с machine_id, и в config.json сохраняется уже привязанный ключ.
    Невалидный ключ не сохраняется (не затирает рабочий).
    """
    key = (key or "").strip()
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
    """Извлекает лицензионный ключ из ссылки вида pixie://license/<KEY>."""
    prefix = "pixie://license/"
    if uri.startswith(prefix):
        return uri[len(prefix):].strip()
    return None


def try_apply_from_argv(argv: list[str]) -> Optional[LicenseCheckResult]:
    """Проверяет sys.argv на pixie://license/... и применяет ключ при находке."""
    for arg in argv[1:]:
        key = parse_pixie_uri(arg)
        if key:
            return apply_license_key(key)
    return None


# ---------------------------------------------------------------------------
# Free/Pro guard
# ---------------------------------------------------------------------------

def requires_pro(feature_message: str = "UE-функции") -> Callable:
    """Декоратор для функций-инструментов: блокирует выполнение без активного Pro."""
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
# AES-GCM шифрование рецептов (ключ выводится из license_key)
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
    # Небольшая диагностика при прямом запуске: python licensing.py
    print("Machine ID:", ensure_machine_id())
    status = get_license_status()
    print("License status:", status.as_dict())
