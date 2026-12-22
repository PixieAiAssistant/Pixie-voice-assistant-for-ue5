"""
license_server.py — сервер выдачи и управления лицензиями Pixie Pro.

Разворачивается на VPS (RuVDS и т.п.). Хранит только приватный RSA-ключ и
SQLite-базу выданных лицензий. НЕ хранит платёжные данные — только
webhook-события от платёжных провайдеров и email/plan/expiry.

Основной канал выдачи ключа — витрина на сайте (страница success.html
после оплаты дёргает GET /license/by-order?order_id=... и показывает ключ
прямо в браузере). Email (SMTP Яндекса) — дублирующий канал на случай,
если пользователь закрыл вкладку/потерял ссылку.

Эндпоинты:
    POST /webhook/lava          — вебхук об оплате от Lava.top
    GET  /license/by-order      — публичный: получить ключ по order_id
                                    (для страницы "Спасибо за покупку" на сайте)
    POST /license/generate      — вручную выдать ключ (X-Admin-Token, JSON-тело)
    POST /license/validate      — проверка отзыва ключа (ключ в JSON-теле); после продления
                                    подписки отдаёт свежий перевыпущенный ключ
    POST /license/activate      — привязка ключа к устройству (первая активация в клиенте)
    POST /license/reset-machine — снять привязку для переноса на другой ПК (X-Admin-Token)
    POST /license/revoke        — отозвать ключ (X-Admin-Token, JSON-тело)
    POST /license/lost          — "забыл ключ": повторно высылает на email
                                    существующий актуальный ключ (по email)
    GET  /promo/status          — публичный: идёт ли акция, сколько подписок осталось
    POST /promo/redeem          — промо-раздача: бесплатный ключ на email по промокоду
    POST /admin/promo/pool      — создать/изменить акцию: общий пул подписок (X-Admin-Token)
    POST /admin/promo/code      — код площадки, списывает из пула (X-Admin-Token)
    POST /admin/promo/stats     — статистика раздачи (X-Admin-Token)

Запуск (разработка):
    uvicorn license_server:app --reload --port 8000

Продакшен (за nginx/systemd, см. deploy/):
    uvicorn license_server:app --host 127.0.0.1 --port 8000 --workers 2

ВАЖНО: этот файл НЕ импортирует основной licensing.py (тот живёт в .exe
клиента), а дублирует минимально необходимую логику подписи ключа — чтобы
сервер и клиент можно было деплоить/обновлять независимо друг от друга.
Формат payload/ключа идентичен issue_license.py, см. docstring там.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import smtplib
import sqlite3
import ssl
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from email.mime.text import MIMEText
from pathlib import Path
from typing import Optional

from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

# ---------------------------------------------------------------------------
# Конфигурация через переменные окружения (.env на VPS, не коммитить!)
# ---------------------------------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent
PRIVATE_KEY_PATH = Path(os.environ.get("PIXIE_PRIVATE_KEY_PATH", str(BASE_DIR / "private_key.pem")))
DB_PATH = Path(os.environ.get("PIXIE_LICENSE_DB", str(BASE_DIR / "licenses.db")))

ADMIN_TOKEN = os.environ.get("PIXIE_ADMIN_TOKEN", "")  # обязателен для /license/generate и /license/revoke
# Аутентификация вебхука Lava (fail-closed: без настроенного способа вебхук отклоняется).
# 1) Ключ, заданный в кабинете Lava для вебхука (приходит в заголовке X-Api-Key).
LAVA_WEBHOOK_SECRET = os.environ.get("LAVA_WEBHOOK_SECRET", "")
# 2) Basic auth (если в кабинете Lava выбран этот тип): оба значения обязательны.
LAVA_WEBHOOK_BASIC_USER = os.environ.get("LAVA_WEBHOOK_BASIC_USER", "")
LAVA_WEBHOOK_BASIC_PASSWORD = os.environ.get("LAVA_WEBHOOK_BASIC_PASSWORD", "")
# Только для локальной разработки: принимать вебхуки без аутентификации.
# Работает лишь при явном PIXIE_DEV_INSECURE_WEBHOOKS=1 и громко пишет об этом в лог.
DEV_INSECURE_WEBHOOKS = os.environ.get("PIXIE_DEV_INSECURE_WEBHOOKS", "") == "1"
# Сколько дней хранить сырые тела вебхуков (webhook_events).
WEBHOOK_RETENTION_DAYS = int(os.environ.get("PIXIE_WEBHOOK_RETENTION_DAYS", "365"))

# ID продуктов Lava -> план. Формат env: "uuid:monthly,uuid:yearly".
# По умолчанию — продукты со страницы цен сайта (site/js/payment_config.js).
_DEFAULT_LAVA_PRODUCTS = (
    "cb23c364-dfb4-43b1-ae98-5805216c63d0:monthly,"
    "3e35ab00-cacd-4418-8dcb-bcf71dbf96c0:yearly"
)
LAVA_PRODUCT_PLANS = {
    pid.strip(): plan.strip()
    for pid, _, plan in (
        item.partition(":") for item in os.environ.get("LAVA_PRODUCT_PLANS", _DEFAULT_LAVA_PRODUCTS).split(",")
    )
    if pid.strip() and plan.strip() in ("monthly", "yearly", "lifetime")
}

# --- SMTP Яндекс (дублирующая отправка ключа на email) ---
SMTP_HOST = os.environ.get("SMTP_HOST", "smtp.yandex.ru")
SMTP_PORT = int(os.environ.get("SMTP_PORT", "465"))
SMTP_USER = os.environ.get("SMTP_USER", "")          # pixie.ai.delivery@ya.ru
SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "")  # пароль приложения Яндекса
SMTP_FROM_EMAIL = os.environ.get("SMTP_FROM_EMAIL", SMTP_USER)


PLAN_DAYS = {"monthly": 31, "yearly": 366, "lifetime": 36500}

# Битовая маска фич — держим в синхроне с Features.PRO_ALL из licensing.py
UE_ACTORS = 1 << 0
UE_BLUEPRINT = 1 << 1
UE_CAMERA = 1 << 2
UE_RECIPES = 1 << 3
PRO_ALL = UE_ACTORS | UE_BLUEPRINT | UE_CAMERA | UE_RECIPES


# Swagger/ReDoc/OpenAPI отключены на проде: публичный интерактивный UI
# позволял любому слать запросы к вебхукам и админ-эндпоинтам «с кнопки».
# Для локальной разработки включается через PIXIE_ENABLE_DOCS=1.
_DOCS_ENABLED = os.environ.get("PIXIE_ENABLE_DOCS", "") == "1"
app = FastAPI(
    title="Pixie License Server",
    version="1.1",
    docs_url="/docs" if _DOCS_ENABLED else None,
    redoc_url="/redoc" if _DOCS_ENABLED else None,
    openapi_url="/openapi.json" if _DOCS_ENABLED else None,
)

# CORS: разрешаем сайту на GitHub Pages (и localhost при разработке) дёргать
# /license/lost и /license/validate напрямую из браузера через fetch().
ALLOWED_ORIGINS = [o.strip() for o in os.environ.get("PIXIE_CORS_ORIGINS", "*").split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)



# ---------------------------------------------------------------------------
# SQLite
# ---------------------------------------------------------------------------

@contextmanager
def db_conn():
    # timeout/busy_timeout: несколько воркеров uvicorn не ловят "database is locked".
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 15000")
    try:
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def _mask_email(email: str) -> str:
    """Email для логов: 'ab***@example.com' (полный адрес в журнал не пишем)."""
    local, _, domain = (email or "").partition("@")
    if not domain:
        return "<no-email>"
    return f"{local[:2]}***@{domain}"


def log(msg: str) -> None:
    print(f"[license_server] {msg}", flush=True)


def init_db() -> None:
    with db_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS licenses (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                email TEXT NOT NULL,
                plan TEXT NOT NULL,
                license_key TEXT NOT NULL,
                machine_id TEXT,
                issued_at TEXT NOT NULL,
                expiry TEXT NOT NULL,
                revoked INTEGER NOT NULL DEFAULT 0,
                payment_provider TEXT,
                payment_txn_id TEXT,
                created_at REAL NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS webhook_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                provider TEXT NOT NULL,
                payload TEXT NOT NULL,
                received_at REAL NOT NULL
            )
            """
        )
        # Привязка к машине (v1.3): при первой активации клиент получает
        # «привязанный» ключ (тот же payload + machine_id), он хранится в bound_key.
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(licenses)").fetchall()}
        if "bound_key" not in cols:
            conn.execute("ALTER TABLE licenses ADD COLUMN bound_key TEXT")
        if "activated_at" not in cols:
            conn.execute("ALTER TABLE licenses ADD COLUMN activated_at TEXT")
        # Привязанные ключи, отозванные при переносе лицензии на другой ПК
        # (через /license/reset-machine): клиент узнаёт об этом при онлайн-проверке.
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS revoked_keys (
                license_key TEXT PRIMARY KEY,
                revoked_at REAL NOT NULL
            )
            """
        )
        conn.execute("CREATE TABLE IF NOT EXISTS rate_events (bucket TEXT NOT NULL, ts REAL NOT NULL)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_rate_events ON rate_events (bucket, ts)")
        # Старые ручные выдачи хранили пустой order_id как '' — приводим к NULL.
        conn.execute("UPDATE licenses SET payment_txn_id = NULL WHERE payment_txn_id = ''")

        wcols = {r["name"] for r in conn.execute("PRAGMA table_info(webhook_events)").fetchall()}
        if "event_type" not in wcols:
            conn.execute("ALTER TABLE webhook_events ADD COLUMN event_type TEXT")

        # Платежи/возвраты: UNIQUE(provider, txn_id, kind) — повторная доставка
        # вебхука (Lava ретраит до ~20 раз) не может выдать второй ключ или
        # продлить подписку дважды.
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS payments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                provider TEXT NOT NULL,
                txn_id TEXT NOT NULL,
                kind TEXT NOT NULL,            -- purchase | renewal | refund | chargeback
                license_id INTEGER,
                parent_txn_id TEXT,
                event TEXT,
                created_at REAL NOT NULL,
                UNIQUE (provider, txn_id, kind)
            )
            """
        )
        # Все идентификаторы платежа из вебхука (contractId, invoiceId, ...) -> лицензия.
        # По ним работают /license/by-order (какой бы ID ни пришёл в редиректе)
        # и отзыв при возврате/чарджбэке (по contractId/parentContractId, а не по email).
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS payment_refs (
                provider TEXT NOT NULL,
                ref TEXT NOT NULL,
                license_id INTEGER NOT NULL,
                PRIMARY KEY (provider, ref)
            )
            """
        )
        # Прежние ключи лицензии после продления (перевыпуска с новым expiry):
        # клиент со старым ключом находит лицензию и получает свежий ключ.
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS license_key_aliases (
                license_key TEXT PRIMARY KEY,
                license_id INTEGER NOT NULL,
                created_at REAL NOT NULL
            )
            """
        )
        # Промо-раздача: общий пул подарочных подписок (лимит на всю акцию, без срока),
        # коды площадок (REDDIT, UE, ...) только для учёта источника, все берут из пула.
        # Одна подарочная подписка на email за всё время.
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS promo_pools (
                name TEXT PRIMARY KEY,
                max_uses INTEGER NOT NULL,
                days INTEGER NOT NULL,
                active INTEGER NOT NULL DEFAULT 1,
                note TEXT,
                created_at REAL NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS promo_codes (
                code TEXT PRIMARY KEY,
                pool TEXT NOT NULL,
                active INTEGER NOT NULL DEFAULT 1,
                note TEXT,
                created_at REAL NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS promo_redemptions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                pool TEXT NOT NULL,
                code TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                license_id INTEGER NOT NULL,
                created_at REAL NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_promo_redemptions_pool ON promo_redemptions (pool)")
        # Дневные счётчики акции по кодам: заходы на страницу, выдачи, отказы по причинам.
        # Только числа — без IP, email и прочих данных о посетителях.
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS promo_daily (
                day TEXT NOT NULL,
                code TEXT NOT NULL,
                metric TEXT NOT NULL,
                n INTEGER NOT NULL,
                PRIMARY KEY (day, code, metric)
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_licenses_email ON licenses (email)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_key_aliases_license ON license_key_aliases (license_id)")

        # Перенос существующих платных лицензий в payments/payment_refs (идемпотентно).
        for row in conn.execute(
            "SELECT id, payment_provider, payment_txn_id, created_at FROM licenses "
            "WHERE payment_txn_id IS NOT NULL AND payment_provider IS NOT NULL AND payment_provider <> ''"
        ).fetchall():
            conn.execute(
                "INSERT OR IGNORE INTO payments (provider, txn_id, kind, license_id, event, created_at) "
                "VALUES (?, ?, 'purchase', ?, 'migrated', ?)",
                (row["payment_provider"], row["payment_txn_id"], row["id"], row["created_at"]),
            )
            conn.execute(
                "INSERT OR IGNORE INTO payment_refs (provider, ref, license_id) VALUES (?, ?, ?)",
                (row["payment_provider"], row["payment_txn_id"], row["id"]),
            )
        try:
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS ux_licenses_payment "
                "ON licenses (payment_provider, payment_txn_id) WHERE payment_txn_id IS NOT NULL"
            )
        except sqlite3.IntegrityError:
            log("ВНИМАНИЕ: в licenses есть дубли payment_txn_id — уникальный индекс не создан "
                "(защиту от дублей обеспечивает таблица payments).")

    # WAL: читатели не блокируют писателя (несколько воркеров uvicorn).
    with db_conn() as conn:
        conn.execute("PRAGMA journal_mode=WAL")


init_db()

if not (LAVA_WEBHOOK_SECRET or (LAVA_WEBHOOK_BASIC_USER and LAVA_WEBHOOK_BASIC_PASSWORD)):
    if DEV_INSECURE_WEBHOOKS:
        log("!!! PIXIE_DEV_INSECURE_WEBHOOKS=1: вебхуки Lava принимаются БЕЗ аутентификации. "
            "Только для локальной разработки, никогда на проде!")
    else:
        log("ВНИМАНИЕ: аутентификация вебхука Lava не настроена — /webhook/lava отвечает 503.")


# ---------------------------------------------------------------------------
# RSA signing (идентично licensing.sign_license_payload)
# ---------------------------------------------------------------------------

def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _load_private_key():
    if not PRIVATE_KEY_PATH.exists():
        raise RuntimeError(
            f"private_key.pem не найден по пути {PRIVATE_KEY_PATH}. "
            "Сгенерируйте пару через gen_keys.py и скопируйте приватный ключ на VPS."
        )
    pem = PRIVATE_KEY_PATH.read_bytes()
    return serialization.load_pem_private_key(pem, password=None)


def sign_license_payload(payload: dict) -> str:
    private_key = _load_private_key()
    payload_bytes = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    signature = private_key.sign(
        payload_bytes,
        padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.MAX_LENGTH),
        hashes.SHA256(),
    )
    return f"{_b64url_encode(payload_bytes)}.{_b64url_encode(signature)}"


_TS_FMT = "%Y-%m-%dT%H:%M:%SZ"


def _parse_ts(value: str) -> datetime:
    return datetime.strptime(value, _TS_FMT).replace(tzinfo=timezone.utc)


def decode_key_payload(key: str) -> dict:
    """Payload ключа без проверки подписи (ключи из нашей же БД/присланные клиентом)."""
    try:
        part = key.split(".", 1)[0]
        data = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _insert_license(conn: sqlite3.Connection, email: str, plan: str, machine_id: Optional[str],
                    payment_provider: str, payment_txn_id: str, days: Optional[int] = None) -> dict:
    if days is None:
        if plan not in PLAN_DAYS:
            raise ValueError(f"Неизвестный план: {plan}")
        days = PLAN_DAYS[plan]

    now = datetime.now(timezone.utc)
    expiry = now + timedelta(days=days)
    user_id = str(uuid.uuid4())

    payload = {
        "user_id": user_id,
        "email": email,
        "plan": plan,
        "issued_at": now.strftime(_TS_FMT),
        "expiry": expiry.strftime(_TS_FMT),
        "features": PRO_ALL,
        "machine_id": machine_id,
    }
    license_key = sign_license_payload(payload)
    cur = conn.execute(
        """
        INSERT INTO licenses (user_id, email, plan, license_key, machine_id,
                               issued_at, expiry, revoked, payment_provider,
                               payment_txn_id, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
        """,
        (
            user_id, email, plan, license_key, machine_id,
            payload["issued_at"], payload["expiry"], payment_provider,
            # Пустой order_id храним как NULL: иначе /license/by-order?order_id=
            # отдал бы первому встречному любой ключ, выданный без order_id.
            (payment_txn_id or None), time.time(),
        ),
    )
    return {
        "license_id": cur.lastrowid,
        "license_key": license_key,
        "pixie_uri": f"pixie://license/{license_key}",
        "payload": payload,
    }


def generate_license(email: str, plan: str, machine_id: Optional[str] = None,
                     payment_provider: str = "", payment_txn_id: str = "") -> dict:
    with db_conn() as conn:
        return _insert_license(conn, email, plan, machine_id, payment_provider, payment_txn_id)


def extend_license(conn: sqlite3.Connection, row: sqlite3.Row, plan: str) -> dict:
    """Продление подписки: тот же лицензионный ID/user_id, новый expiry.

    Новый срок отсчитывается от max(сейчас, текущий expiry) — оплаченный остаток
    не теряется. Ключ подписан заново (expiry зашит в подпись), как исходный,
    так и привязанный к ПК. Прежние ключи сохраняются в license_key_aliases:
    клиент со старым ключом при онлайн-проверке (/license/validate) получает
    свежий привязанный ключ и сохраняет его сам — переактивация не нужна.
    """
    if plan not in PLAN_DAYS:
        plan = row["plan"] if row["plan"] in PLAN_DAYS else "monthly"
    now = datetime.now(timezone.utc)
    base = max(now, _parse_ts(row["expiry"]))
    new_expiry = (base + timedelta(days=PLAN_DAYS[plan])).strftime(_TS_FMT)

    payload = decode_key_payload(row["license_key"])
    payload["plan"] = plan
    payload["expiry"] = new_expiry
    payload["machine_id"] = None
    new_key = sign_license_payload(payload)

    new_bound = None
    if row["machine_id"]:
        bound_payload = dict(payload, machine_id=row["machine_id"])
        new_bound = sign_license_payload(bound_payload)

    ts = time.time()
    for old in (row["license_key"], row["bound_key"]):
        if old:
            conn.execute(
                "INSERT OR IGNORE INTO license_key_aliases (license_key, license_id, created_at) VALUES (?, ?, ?)",
                (old, row["id"], ts),
            )
    conn.execute(
        "UPDATE licenses SET license_key = ?, bound_key = ?, expiry = ?, plan = ? WHERE id = ?",
        (new_key, new_bound, new_expiry, plan, row["id"]),
    )
    return {"license_id": row["id"], "license_key": new_key, "payload": payload}


def find_latest_license_by_email(email: str) -> Optional[sqlite3.Row]:
    with db_conn() as conn:
        row = conn.execute(
            "SELECT * FROM licenses WHERE email = ? COLLATE NOCASE AND revoked = 0 "
            # Самая долгая, а не последняя по дате: купивший год и позже взявший подарочный месяц
            # получал по «забыл ключ» подарочный ключ, а перенос на другой ПК отвязывал не ту лицензию.
            "ORDER BY expiry DESC, created_at DESC LIMIT 1",
            (email,),
        ).fetchone()
        return row


def find_license_by_any_key(key: str) -> Optional[sqlite3.Row]:
    """Ищет лицензию по исходному ключу (из письма/success.html), по привязанному
    или по прежнему ключу, выданному до продления подписки."""
    with db_conn() as conn:
        row = conn.execute(
            "SELECT * FROM licenses WHERE license_key = ? OR bound_key = ? LIMIT 1",
            (key, key),
        ).fetchone()
        if row:
            return row
        return conn.execute(
            "SELECT l.* FROM license_key_aliases a JOIN licenses l ON l.id = a.license_id "
            "WHERE a.license_key = ? LIMIT 1",
            (key,),
        ).fetchone()


def is_key_in_revoked_list(key: str) -> bool:
    with db_conn() as conn:
        return conn.execute(
            "SELECT 1 FROM revoked_keys WHERE license_key = ?", (key,)
        ).fetchone() is not None


def find_license_by_order_id(order_id: str) -> Optional[sqlite3.Row]:
    """Ищет лицензию по любому идентификатору платежа из вебхука
    (contractId, invoiceId, ...), с фолбэком на licenses.payment_txn_id.

    Используется страницей success.html: какой бы параметр ни дописал
    провайдер в редирект, он найдётся, если был в теле вебхука.
    """
    if not order_id:
        return None
    with db_conn() as conn:
        row = conn.execute(
            "SELECT l.* FROM payment_refs r JOIN licenses l ON l.id = r.license_id "
            "WHERE r.ref = ? ORDER BY l.created_at DESC LIMIT 1",
            (order_id,),
        ).fetchone()
        if row:
            return row
        return conn.execute(
            "SELECT * FROM licenses WHERE payment_txn_id = ? ORDER BY created_at DESC LIMIT 1",
            (order_id,),
        ).fetchone()



def revoke_license_by_key(license_key: str) -> bool:
    row = find_license_by_any_key(license_key)
    if not row:
        return False
    with db_conn() as conn:
        conn.execute("UPDATE licenses SET revoked = 1 WHERE id = ?", (row["id"],))
    return True


def log_webhook_event(provider: str, payload: dict, event_type: str = "") -> None:
    now = time.time()
    with db_conn() as conn:
        conn.execute(
            "INSERT INTO webhook_events (provider, payload, received_at, event_type) VALUES (?, ?, ?, ?)",
            (provider, json.dumps(payload, ensure_ascii=False), now, event_type or None),
        )
        # Ретеншн сырых тел (там email покупателей).
        conn.execute("DELETE FROM webhook_events WHERE received_at < ?", (now - WEBHOOK_RETENTION_DAYS * 86400,))


# ---------------------------------------------------------------------------
# Rate limiting (SQLite, общий для всех воркеров uvicorn)
# ---------------------------------------------------------------------------

def client_ip(request: Request) -> str:
    """IP клиента за nginx: X-Real-IP, иначе последний адрес из X-Forwarded-For
    (его дописывает сам nginx), иначе адрес соединения."""
    real = request.headers.get("x-real-ip", "").strip()
    if real:
        return real
    xff = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()]
    if xff:
        return xff[-1]
    return request.client.host if request.client else "unknown"


def rate_limit(bucket: str, limit: int, window_seconds: int) -> None:
    """Не больше limit событий в bucket за window_seconds, иначе 429."""
    now = time.time()
    with db_conn() as conn:
        conn.execute("DELETE FROM rate_events WHERE ts < ?", (now - 86400,))
        count = conn.execute(
            "SELECT COUNT(*) FROM rate_events WHERE bucket = ? AND ts >= ?",
            (bucket, now - window_seconds),
        ).fetchone()[0]
        if count >= limit:
            raise HTTPException(status_code=429, detail="Слишком много запросов. Попробуйте позже.")
        conn.execute("INSERT INTO rate_events (bucket, ts) VALUES (?, ?)", (bucket, now))


# ---------------------------------------------------------------------------
# Email (SMTP Яндекс, дублирующий канал — основной канал — сайт)
# ---------------------------------------------------------------------------

def send_license_email(email: str, license_key: str, plan: str, expiry: str, kind: str = "purchase") -> bool:
    """Отправляет письмо с ключом через SMTP Яндекса (SSL, порт 465).

    Вызывается в фоне (BackgroundTasks) — после того как ответ уже ушёл
    платёжному провайдеру, поэтому медленный SMTP не вызывает ретраев вебхука.
    Ключ НИКОГДА не пишется в лог — ни при отсутствии SMTP, ни при ошибке.
    kind: purchase | renewal | resend.
    """
    if not SMTP_USER or not SMTP_PASSWORD:
        log(f"SMTP не настроен — письмо для {_mask_email(email)} не отправлено "
            f"(ключ доступен на success.html / через поддержку).")
        return False

    if kind == "renewal":
        subject = "Your Pixie Pro subscription has been renewed"
        intro = (
            f"Your Pixie Pro subscription ({plan}) has been renewed. Thank you!\n\n"
            f"Pixie picks up the renewed license automatically the next time it is online —\n"
            f"you don't need to do anything. If needed, here is the renewed key:\n"
        )
    elif kind == "promo":
        subject = "Your free month of Pixie Pro"
        intro = (
            "Thanks for trying Pixie! Here is your free Pixie Pro key (one month).\n"
            "We'd love your feedback — just reply to this email: what worked, what broke,\n"
            "what you'd want next.\n\nYour license key:\n"
        )
    elif kind == "resend":
        subject = "Your Pixie Pro license key"
        intro = "Here is your current Pixie Pro license key, as requested:\n"
    else:
        subject = "Your Pixie Pro license key"
        intro = f"Thanks for purchasing Pixie Pro ({plan})!\n\nYour license key:\n"
    body = (
        f"{intro}{license_key}\n\n"
        f"Click to auto-apply (Windows, after installing Pixie):\n"
        f"pixie://license/{license_key}\n\n"
        f"Or paste the key manually into the Pixie activation window.\n\n"
        f"Valid until: {expiry}\n\n"
        f"Lost this email? Use the 'Lost your key?' section on https://pixie-ai.pro with this email address.\n"
        f"Support: {SMTP_FROM_EMAIL}\n"
    )

    msg = MIMEText(body, "plain", "utf-8")
    msg["Subject"] = subject
    msg["From"] = SMTP_FROM_EMAIL
    msg["To"] = email

    try:
        context = ssl.create_default_context()
        with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, context=context, timeout=15) as server:
            server.login(SMTP_USER, SMTP_PASSWORD)
            server.sendmail(SMTP_FROM_EMAIL, [email], msg.as_string())
        log(f"Письмо ({kind}) отправлено: {_mask_email(email)}")
        return True
    except Exception as exc:
        log(f"Ошибка отправки email ({kind}) для {_mask_email(email)}: {type(exc).__name__}: {exc}")
        return False



# ---------------------------------------------------------------------------
# Webhook signature verification
# ---------------------------------------------------------------------------

def _consteq(a: str, b: str) -> bool:
    return hmac.compare_digest((a or "").encode("utf-8"), (b or "").encode("utf-8"))


def _verify_lava_auth(x_api_key: str, authorization: str) -> None:
    """Аутентификация вебхука Lava.top. HMAC-подписи у Lava нет
    (https://developers.lava.top/ru) — продавец задаёт в кабинете
    (Интеграции → API → вебхук) либо «API key вашего сервиса» (заголовок
    X-Api-Key), либо Basic-авторизацию. Принимается любой настроенный способ.

    Fail-closed: если ни один способ не настроен — 503 (Lava повторит доставку
    позже), а пустые секреты никогда не считаются совпадением. Исключение —
    только явный PIXIE_DEV_INSECURE_WEBHOOKS=1 для локальной разработки.
    """
    api_key_on = bool(LAVA_WEBHOOK_SECRET)
    basic_on = bool(LAVA_WEBHOOK_BASIC_USER and LAVA_WEBHOOK_BASIC_PASSWORD)
    if not api_key_on and not basic_on:
        if DEV_INSECURE_WEBHOOKS:
            return
        raise HTTPException(status_code=503, detail="Webhook is not configured")

    if api_key_on and x_api_key and _consteq(x_api_key, LAVA_WEBHOOK_SECRET):
        return
    if basic_on and authorization[:6].lower() == "basic ":
        try:
            user, _, password = base64.b64decode(authorization[6:].strip()).decode("utf-8").partition(":")
        except Exception:
            user, password = "", ""
        # Обе проверки выполняются всегда (без раннего выхода по логину).
        ok_user = _consteq(user, LAVA_WEBHOOK_BASIC_USER)
        ok_pass = _consteq(password, LAVA_WEBHOOK_BASIC_PASSWORD)
        if ok_user and ok_pass:
            return
    raise HTTPException(status_code=401, detail="Invalid webhook credentials")


def _lava_plan_for_product(product_id: str, title: str) -> Optional[str]:
    """План по ID продукта Lava (LAVA_PRODUCT_PLANS), иначе по названию."""
    if product_id and product_id in LAVA_PRODUCT_PLANS:
        return LAVA_PRODUCT_PLANS[product_id]
    t = (title or "").lower()
    if any(w in t for w in ("year", "annual", "год", "годов")):
        return "yearly"
    if any(w in t for w in ("month", "месяц", "мес")):
        return "monthly"
    return None


# ---------------------------------------------------------------------------
# Эндпоинты
# ---------------------------------------------------------------------------

@app.get("/")
def root():
    return {"service": "Pixie License Server", "status": "ok"}


@app.get("/health")
def health():
    """Health-check для systemd/nginx/мониторинга."""
    return {"status": "ok", "service": "pixie-license", "version": app.version}


_LAVA_PAID_EVENTS = {"payment.success", "subscription.recurring.payment.success"}
_LAVA_RENEWAL_EVENTS = {"subscription.recurring.payment.success"}
_LAVA_REVOKE_EVENTS = {"refund.success": "refund", "chargeback.initiated": "chargeback"}

# Поля тела вебхука, в которых Lava передаёт идентификаторы платежа (camelCase у
# payment/subscription-событий, snake_case в конверте refund/chargeback).
_LAVA_REF_FIELDS = ("contractId", "contract_id", "invoiceId", "invoice_id", "orderId", "order_id",
                    "paymentId", "payment_id", "transactionId", "transaction_id")
_LAVA_PARENT_FIELDS = ("parentContractId", "parent_contract_id")


def _clean_ref(value) -> str:
    v = str(value or "").strip()
    return v if 6 <= len(v) <= 128 else ""


def _lava_refs(body: dict) -> tuple[list[str], str]:
    """(все ID этого платежа, ID исходной подписки) из тела вебхука."""
    refs: list[str] = []
    for f in _LAVA_REF_FIELDS:
        v = _clean_ref(body.get(f))
        if v and v not in refs:
            refs.append(v)
    parent = ""
    for f in _LAVA_PARENT_FIELDS:
        parent = parent or _clean_ref(body.get(f))
    return refs, parent


def _license_by_ref(conn: sqlite3.Connection, provider: str, refs: list[str]) -> Optional[sqlite3.Row]:
    for ref in refs:
        row = conn.execute(
            "SELECT l.* FROM payment_refs r JOIN licenses l ON l.id = r.license_id "
            "WHERE r.provider = ? AND r.ref = ?",
            (provider, ref),
        ).fetchone()
        if row:
            return row
    return None


def _single_active_lava_license(conn: sqlite3.Connection, email: str) -> Optional[sqlite3.Row]:
    """Единственная активная Lava-лицензия покупателя или None (если их 0 или >1 —
    угадывать нельзя: можно отозвать/продлить не ту)."""
    if not email:
        return None
    rows = conn.execute(
        "SELECT * FROM licenses WHERE email = ? COLLATE NOCASE AND payment_provider = 'lava' AND revoked = 0",
        (email,),
    ).fetchall()
    return rows[0] if len(rows) == 1 else None


def process_lava_payment(event: str, email: str, plan: str, txn_id: str,
                         refs: list[str], parent: str) -> dict:
    """Выдача или продление по оплате. Атомарно (BEGIN IMMEDIATE) и идемпотентно:
    UNIQUE(provider, txn_id, kind) в payments + проверка до записи.

    Возвращает {"status": "issued"|"renewed"|"duplicate", "license_key", "plan", "expiry"}.
    """
    is_renewal = event in _LAVA_RENEWAL_EVENTS
    with db_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        dup = conn.execute(
            "SELECT license_id FROM payments WHERE provider = 'lava' AND txn_id = ? "
            "AND kind IN ('purchase', 'renewal')",
            (txn_id,),
        ).fetchone()
        if dup:
            return {"status": "duplicate", "license_id": dup["license_id"]}

        target = None
        if is_renewal:
            if parent:
                target = _license_by_ref(conn, "lava", [parent])
            if target is None:
                # parentContractId неизвестен (вебхук первой покупки потерян/старый формат):
                # продлеваем, только если у покупателя ровно одна активная Lava-лицензия.
                target = _single_active_lava_license(conn, email)
            if target is not None and target["revoked"]:
                target = None

        if target is not None:
            result = extend_license(conn, target, plan)
            kind, status = "renewal", "renewed"
        else:
            result = _insert_license(conn, email, plan, None, "lava", txn_id)
            kind, status = "purchase", "issued"

        license_id = result["license_id"]
        conn.execute(
            "INSERT INTO payments (provider, txn_id, kind, license_id, parent_txn_id, event, created_at) "
            "VALUES ('lava', ?, ?, ?, ?, ?, ?)",
            (txn_id, kind, license_id, parent or None, event, time.time()),
        )
        for ref in [txn_id, *refs]:
            conn.execute(
                "INSERT OR IGNORE INTO payment_refs (provider, ref, license_id) VALUES ('lava', ?, ?)",
                (ref, license_id),
            )
        return {
            "status": status,
            "license_id": license_id,
            "license_key": result["license_key"],
            "plan": result["payload"]["plan"],
            "expiry": result["payload"]["expiry"],
        }


def process_lava_revocation(kind: str, email: str, refs: list[str], parent: str, event_id: str) -> dict:
    """Возврат/чарджбэк: отзывает лицензию, к которой относится платёж
    (по contractId/invoiceId/parentContractId). Фолбэк по email — только если
    у покупателя ровно одна активная Lava-лицензия; иначе — ручной разбор
    (сырое тело лежит в webhook_events)."""
    with db_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = _license_by_ref(conn, "lava", refs + ([parent] if parent else []))
        matched_by = "payment_id" if row else ""
        if row is None:
            row = _single_active_lava_license(conn, email)
            matched_by = "email" if row else ""
        if row is None:
            return {"revoked": 0, "manual_review": True}

        changed = conn.execute("UPDATE licenses SET revoked = 1 WHERE id = ? AND revoked = 0", (row["id"],)).rowcount
        conn.execute(
            "INSERT OR IGNORE INTO payments (provider, txn_id, kind, license_id, parent_txn_id, event, created_at) "
            "VALUES ('lava', ?, ?, ?, ?, ?, ?)",
            (event_id or (refs[0] if refs else f"lic-{row['id']}"), kind, row["id"], parent or None,
             kind, time.time()),
        )
        return {"revoked": changed, "license_id": row["id"], "matched_by": matched_by}


@app.post("/webhook/lava")
async def webhook_lava(request: Request, background: BackgroundTasks,
                       x_api_key: str = Header(default=""), authorization: str = Header(default="")):
    """Вебхук Lava.top. Формат событий — https://developers.lava.top/ru:

    - payment.* / subscription.*: плоский camelCase — eventType, contractId,
      parentContractId, buyer{email}, product{id,title}, amount, currency, status;
    - refund.success / chargeback.initiated: конверт {event_id, event_type,
      created_at, data{customer_email, product{product_id, ...}, ...}}.

    Lava считает доставку успешной только при 2xx за 10 с и иначе повторяет
    до ~20 раз: письмо уходит в фоне ПОСЛЕ ответа, на неизвестные события — 200.
    Идемпотентность — по contractId (таблица payments). Сырое тело всегда
    пишется в webhook_events — по нему сверяется формат и разбираются спорные случаи.
    """
    _verify_lava_auth(x_api_key, authorization)
    raw_body = await request.body()
    try:
        data = json.loads(raw_body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(status_code=400, detail="Invalid JSON body")
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Invalid JSON body")

    event = str(data.get("eventType") or data.get("event_type") or "").strip()
    log_webhook_event("lava", data, event)
    body = data["data"] if isinstance(data.get("data"), dict) else data
    buyer = body.get("buyer") if isinstance(body.get("buyer"), dict) else {}
    product = body.get("product") if isinstance(body.get("product"), dict) else {}
    email = str(buyer.get("email") or body.get("customer_email") or body.get("email") or "").strip()
    product_id = str(product.get("id") or product.get("product_id") or body.get("productId") or "").strip()
    title = str(product.get("title") or product.get("name") or product.get("product_name") or "")
    refs, parent = _lava_refs(body)
    if body is not data:  # конверт: ID могут лежать и на верхнем уровне
        top_refs, top_parent = _lava_refs(data)
        refs += [r for r in top_refs if r not in refs]
        parent = parent or top_parent

    if event in _LAVA_PAID_EVENTS:
        # Уникальный ID платежа: contractId (у продления — свой contractId,
        # parentContractId указывает на исходную подписку). Если его нет —
        # хэш тела: повторы доставки приходят с тем же телом.
        txn_id = refs[0] if refs else _clean_ref(body.get("id"))
        if not txn_id:
            txn_id = "body-" + hashlib.sha256(raw_body).hexdigest()[:32]
        if not email or "@" not in email:
            log(f"Lava {event}: нет email в теле, ключ не выдан (txn={txn_id}) — нужен ручной разбор")
            return JSONResponse({"ok": True, "skipped": "no buyer email"})

        plan = _lava_plan_for_product(product_id, title)
        if plan is None:
            # Деньги получены — ключ выдаём в любом случае, но громко логируем,
            # чтобы добавить продукт в LAVA_PRODUCT_PLANS.
            plan = "monthly"
            log(f"ВНИМАНИЕ: неизвестный продукт Lava id={product_id!r} title={title!r} — "
                f"выдан monthly. Добавьте его в LAVA_PRODUCT_PLANS.")

        res = process_lava_payment(event, email, plan, txn_id, refs, parent)
        if res["status"] == "duplicate":
            return JSONResponse({"ok": True, "duplicate": True})
        log(f"Lava {event}: {res['status']} license_id={res['license_id']} plan={res['plan']} "
            f"expiry={res['expiry']} txn={txn_id} buyer={_mask_email(email)}")
        background.add_task(
            send_license_email, email, res["license_key"], res["plan"], res["expiry"],
            "renewal" if res["status"] == "renewed" else "purchase",
        )
        return JSONResponse({"ok": True, "status": res["status"], "plan": res["plan"]})

    if event in _LAVA_REVOKE_EVENTS:
        kind = _LAVA_REVOKE_EVENTS[event]
        event_id = _clean_ref(data.get("event_id") or data.get("eventId"))
        res = process_lava_revocation(kind, email, refs, parent, event_id)
        if res.get("manual_review"):
            log(f"Lava {event}: НЕ удалось однозначно определить лицензию (refs={refs}, parent={parent!r}, "
                f"buyer={_mask_email(email)}) — нужен ручной отзыв через /license/revoke")
        else:
            log(f"Lava {event}: license_id={res['license_id']} отозвана={res['revoked']} "
                f"(по {res['matched_by']})")
        return JSONResponse({"ok": True, "revoked": res.get("revoked", 0)})

    # payment.failed, subscription.recurring.payment.failed, subscription.cancelled
    # и любые новые типы: ничего не делаем (при отмене подписки лицензия просто
    # доживает до оплаченного expiry — деньги за период уже получены), но обязательно 200.
    return JSONResponse({"ok": True, "ignored": event or "unknown"})


def _require_admin(token: Optional[str]) -> None:
    if not ADMIN_TOKEN or not hmac.compare_digest((token or "").encode(), ADMIN_TOKEN.encode()):
        raise HTTPException(status_code=401, detail="Неверный или отсутствующий admin token")


async def _json_body(request: Request) -> dict:
    try:
        body = await request.json()
    except Exception:
        body = None
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Invalid JSON body")
    return body


# Админ-эндпоинты: только POST, токен в заголовке X-Admin-Token, данные в
# JSON-теле — чтобы токен, ключи и email не попадали в URL и логи nginx/journald.

@app.post("/license/generate")
async def license_generate(request: Request, background: BackgroundTasks, x_admin_token: str = Header(default="")):
    """Ручная выдача ключа (поддержка/тесты).
    Тело: {"email": "...", "plan": "monthly|yearly|lifetime", "machine_id": null, "send_email": true}"""
    _require_admin(x_admin_token)
    body = await _json_body(request)
    email = str(body.get("email", "")).strip()
    plan = str(body.get("plan", "monthly")).strip()
    machine_id = body.get("machine_id") or None
    if not email:
        raise HTTPException(status_code=400, detail="Нужен email")
    try:
        result = generate_license(email=email, plan=plan, machine_id=machine_id, payment_provider="manual")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if body.get("send_email", True):
        background.add_task(send_license_email, email, result["license_key"], plan, result["payload"]["expiry"])
    return result


@app.post("/license/revoke")
async def license_revoke(request: Request, x_admin_token: str = Header(default="")):
    """Отзыв ключа. Тело: {"key": "<исходный, привязанный или прежний ключ>"}"""
    _require_admin(x_admin_token)
    key = str((await _json_body(request)).get("key", "")).strip()
    if not key:
        raise HTTPException(status_code=400, detail="Нужен key")
    ok = revoke_license_by_key(key)
    if not ok:
        raise HTTPException(status_code=404, detail="Ключ не найден")
    return {"revoked": True}


def _current_key_for(presented: str, row: sqlite3.Row) -> Optional[str]:
    """Актуальный ключ того же вида, что предъявлен: привязанный к тому же ПК —
    для привязанного, исходный — для исходного. Чужой привязанный не отдаём."""
    machine = decode_key_payload(presented).get("machine_id")
    if machine:
        return row["bound_key"] if row["machine_id"] == machine else None
    return row["license_key"]


def _validate_key(key: str) -> dict:
    """Проверка ключа для POST /license/validate.

    Если подписка продлена (ключ перевыпущен с новым expiry), в ответе есть
    "license_key" — свежий ключ того же вида; клиент проверяет его подпись
    локально и сохраняет вместо старого. Email в ответ не включается.
    """
    if is_key_in_revoked_list(key):
        return {"valid": False, "reason": "Лицензия перенесена на другое устройство"}
    row = find_license_by_any_key(key)
    if not row:
        return {"valid": False, "reason": "Ключ не найден в базе"}
    if row["revoked"]:
        return {"valid": False, "reason": "Ключ отозван"}
    if _parse_ts(row["expiry"]) < datetime.now(timezone.utc):
        return {"valid": False, "reason": "Срок действия истёк", "expiry": row["expiry"]}
    result = {"valid": True, "plan": row["plan"], "expiry": row["expiry"]}
    current = _current_key_for(key, row)
    if current and current != key:
        result["license_key"] = current
    return result


# GET /license/validate?key=... удалён: ключ в URL попадал в логи nginx.
# Все клиенты (включая выпущенный v1.2.8) используют POST с ключом в теле.

@app.post("/license/validate")
async def license_validate_post(request: Request):
    """Проверка отзыва ключа: клиент присылает {"key": "..."} в JSON-теле.

    Возвращает {"valid": bool, "reason": str} — формат ожидается в
    agent/licensing.py::_check_revocation_detail. При любой ошибке парсинга
    отвечаем valid=True (fail-open), чтобы сбой сервера не блокировал
    офлайн-лицензию.
    """
    rate_limit(f"validate:{client_ip(request)}", limit=60, window_seconds=60)
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    key = str((payload if isinstance(payload, dict) else {}).get("key", "")).strip()
    if not key:
        return {"valid": True, "reason": "empty key (fail-open)"}
    return _validate_key(key)


_MACHINE_ID_RE = re.compile(r"^[0-9a-f]{64}$")


@app.post("/license/activate")
async def license_activate(request: Request):
    """Привязка ключа к устройству при первой активации в клиенте.

    Тело: {"key": "<ключ из письма или уже привязанный>", "machine_id": "<sha256 hex>"}.
    Ответ 200: {"license_key": "<привязанный ключ>", ...} — клиент сохраняет его
    вместо исходного и дальше проверяет офлайн (RSA + совпадение machine_id).

    Повторная активация на том же устройстве (переустановка) идемпотентна и
    возвращает тот же привязанный ключ. Другое устройство получает 409 —
    перенос делается через поддержку (/license/reset-machine).
    """
    rate_limit(f"activate:{client_ip(request)}", limit=20, window_seconds=3600)
    body = await _json_body(request)
    key = str(body.get("key", "")).strip()
    machine_id = str(body.get("machine_id", "")).strip().lower()
    if not key or not _MACHINE_ID_RE.match(machine_id):
        raise HTTPException(status_code=400, detail="Нужны key и machine_id")

    if is_key_in_revoked_list(key):
        raise HTTPException(status_code=403, detail="Лицензия перенесена на другое устройство")
    row = find_license_by_any_key(key)
    if not row:
        raise HTTPException(status_code=404, detail="Ключ не найден")
    if row["revoked"]:
        raise HTTPException(status_code=403, detail="Лицензия отозвана")
    expiry_dt = datetime.strptime(row["expiry"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    if expiry_dt < datetime.now(timezone.utc):
        raise HTTPException(status_code=403, detail="Срок действия лицензии истёк")

    bound_machine = row["machine_id"]
    if row["payment_provider"] == "promo" and not bound_machine:
        # Одна промо-лицензия на устройство: вторая (с другого email) не активируется.
        with db_conn() as conn:
            other = conn.execute(
                "SELECT 1 FROM licenses WHERE payment_provider = 'promo' AND machine_id = ? AND id <> ? LIMIT 1",
                (machine_id, row["id"]),
            ).fetchone()
        if other:
            raise HTTPException(status_code=409, detail="На этом устройстве уже активирована промо-лицензия Pixie Pro.")

    if bound_machine and bound_machine != machine_id:
        raise HTTPException(
            status_code=409,
            detail="Лицензия уже активирована на другом устройстве. Для переноса напишите в поддержку.",
        )

    if bound_machine == machine_id:
        # Уже привязан к этому ПК: отдаём существующий привязанный ключ.
        # (Ключ, выданный вручную сразу с machine_id, сам по себе привязан.)
        bound_key = row["bound_key"] or row["license_key"]
    else:
        # Первая активация: тот же payload, что в исходном ключе, + machine_id.
        payload_part = row["license_key"].split(".", 1)[0]
        payload = json.loads(base64.urlsafe_b64decode(payload_part + "=" * (-len(payload_part) % 4)))
        payload["machine_id"] = machine_id
        bound_key = sign_license_payload(payload)
        with db_conn() as conn:
            cur = conn.execute(
                "UPDATE licenses SET machine_id = ?, bound_key = ?, activated_at = ? "
                "WHERE id = ? AND machine_id IS NULL",
                (machine_id, bound_key, datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), row["id"]),
            )
            if cur.rowcount == 0:
                # Параллельная активация с другого ПК успела раньше.
                raise HTTPException(status_code=409, detail="Лицензия уже активирована на другом устройстве.")

    return {
        "license_key": bound_key,
        "plan": row["plan"],
        "expiry": row["expiry"],
    }


@app.post("/license/reset-machine")
async def license_reset_machine(request: Request, x_admin_token: str = Header(default="")):
    """Перенос лицензии на другой ПК (ручная поддержка). Защищено X-Admin-Token.
    Тело: {"email": "..."}

    Снимает привязку у актуальной лицензии этого email; старый привязанный
    ключ попадает в revoked_keys и перестаёт работать на старом ПК при его
    ближайшей онлайн-проверке. Пользователь активирует исходный ключ заново.
    """
    _require_admin(x_admin_token)
    email = str((await _json_body(request)).get("email", "")).strip()
    if not email:
        raise HTTPException(status_code=400, detail="Нужен email")
    row = find_latest_license_by_email(email)
    if not row:
        raise HTTPException(status_code=404, detail="Лицензия не найдена")
    with db_conn() as conn:
        # Отзываем привязанный ключ и все прежние привязанные ключи (до продлений).
        old_bound = [row["bound_key"]] if row["bound_key"] else []
        for a in conn.execute(
            "SELECT license_key FROM license_key_aliases WHERE license_id = ?", (row["id"],)
        ).fetchall():
            if decode_key_payload(a["license_key"]).get("machine_id"):
                old_bound.append(a["license_key"])
        for k in old_bound:
            conn.execute(
                "INSERT OR IGNORE INTO revoked_keys (license_key, revoked_at) VALUES (?, ?)",
                (k, time.time()),
            )
        conn.execute(
            "UPDATE licenses SET machine_id = NULL, bound_key = NULL, activated_at = NULL WHERE id = ?",
            (row["id"],),
        )
    return {"reset": True, "email": email}


@app.get("/license/by-order")
def license_by_order(request: Request, order_id: str = Query(...)):
    """Публичный эндпоинт: получить ключ по ID платежа (для success.html).

    Флоу: покупатель платит на Lava.top -> Lava шлёт вебхук (сервер сохраняет
    все ID платежа: contractId, invoiceId, ...) -> редиректит браузер на
    https://pixie-ai.pro/success.html?<какой-то ID> -> страница опрашивает
    этот эндпоинт. Если ID в редиректе нет или он не совпал, success.html
    предлагает фолбэк: письмо с ключом через /license/lost.

    ID платежа непредсказуем (UUID провайдера) и известен только покупателю.
    Ответ содержит только ключ/план/срок — email покупателя не возвращается.
    Лимит по IP защищает от перебора.
    """
    order_id = order_id.strip()
    if not 6 <= len(order_id) <= 128:
        raise HTTPException(status_code=400, detail="Некорректный order_id")
    rate_limit(f"by-order:{client_ip(request)}", limit=120, window_seconds=600)
    row = find_license_by_order_id(order_id)
    if not row or row["revoked"]:
        return JSONResponse(
            {"ready": False, "reason": "Платёж пока не обработан. Подождите несколько секунд и обновите страницу."},
            status_code=202,
        )
    return {
        "ready": True,
        "license_key": row["license_key"],
        "pixie_uri": f"pixie://license/{row['license_key']}",
        "plan": row["plan"],
        "expiry": row["expiry"],
    }


# ---------------------------------------------------------------------------
# Промо-раздача (подарочные подписки Pro по промокоду)
# ---------------------------------------------------------------------------
#
# Акция = пул (например, 100 подписок по 31 дню) без срока действия: она идёт,
# пока пул не исчерпан (или пока его не выключат вручную). Коды площадок
# (REDDIT, UE, HABR, ...) не имеют своих лимитов — все списывают из общего пула,
# а нужны только для статистики «откуда пришли люди».
#
# Ключ НЕ показывается на странице — только уходит на email: так подтверждается
# владение адресом, и боты, собирающие ключи со страницы, ничего не получают.
# Ограничения: атомарный лимит пула, одна подарочная подписка на email за всё
# время, лимит по IP, одноразовые почтовые домены отклоняются, одна промо-
# лицензия на устройство (проверяется при активации).

_PROMO_CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9-]{2,31}$")
_EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")
_DISPOSABLE_DOMAINS = {
    "mailinator.com", "guerrillamail.com", "guerrillamail.net", "sharklasers.com", "grr.la",
    "10minutemail.com", "10minutemail.net", "temp-mail.org", "tempmail.com", "temp-mail.io",
    "yopmail.com", "yopmail.net", "trashmail.com", "maildrop.cc", "getnada.com", "dispostable.com",
    "throwawaymail.com", "mintemail.com", "mohmal.com", "emailondeck.com", "fakeinbox.com",
    "tempmailo.com", "minuteinbox.com", "mailnesia.com", "spamgourmet.com", "burnermail.io",
}


def _pool_used(conn: sqlite3.Connection, pool: str) -> int:
    return conn.execute("SELECT COUNT(*) FROM promo_redemptions WHERE pool = ?", (pool,)).fetchone()[0]


def _promo_state(conn: sqlite3.Connection, code: str) -> tuple[Optional[sqlite3.Row], str, int]:
    """(пул, причина недоступности или '', осталось в пуле).
    Причины: invalid — кода нет/выключен; ended — акция завершена (пул исчерпан или выключен)."""
    c = conn.execute("SELECT * FROM promo_codes WHERE code = ?", (code,)).fetchone()
    if not c or not c["active"]:
        return None, "invalid", 0
    pool = conn.execute("SELECT * FROM promo_pools WHERE name = ?", (c["pool"],)).fetchone()
    if not pool:
        return None, "invalid", 0
    remaining = max(0, pool["max_uses"] - _pool_used(conn, pool["name"]))
    if not pool["active"] or remaining <= 0:
        return pool, "ended", 0
    return pool, "", remaining


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _promo_count(code: str, metric: str) -> None:
    """+1 к дневному счётчику (код, метрика). Только для существующих кодов —
    мусорные коды не раздувают таблицу. Никаких данных о человеке не хранится.
    Метрики: view, redeemed, reject_<причина>."""
    try:
        with db_conn() as conn:
            if not conn.execute("SELECT 1 FROM promo_codes WHERE code = ?", (code,)).fetchone():
                return
            conn.execute(
                "INSERT INTO promo_daily (day, code, metric, n) VALUES (?, ?, ?, 1) "
                "ON CONFLICT(day, code, metric) DO UPDATE SET n = n + 1",
                (_today(), code, metric),
            )
    except sqlite3.Error as exc:  # статистика не должна ломать выдачу
        log(f"promo_daily: {exc}")


@app.get("/promo/status")
def promo_status(request: Request, code: str = Query(...), view: int = Query(0)):
    """Публичный: идёт ли акция по этому коду и сколько подписок осталось (общий счётчик).
    view=1 — страница акции открыта (засчитывается заход; страница шлёт его раз за сессию)."""
    rate_limit(f"promo-status:{client_ip(request)}", limit=60, window_seconds=600)
    code = code.strip().upper()
    if not _PROMO_CODE_RE.match(code):
        return {"available": False, "reason": "invalid"}
    if view == 1:
        _promo_count(code, "view")
    with db_conn() as conn:
        pool, reason, remaining = _promo_state(conn, code)
        if reason:
            return {"available": False, "reason": reason}
        return {"available": True, "remaining": remaining, "total": pool["max_uses"], "days": pool["days"]}


_PROMO_MESSAGES = {
    "invalid": "Промокод не найден",
    "ended": "Акция завершена: все подарочные подписки уже разобраны",
}


@app.post("/promo/redeem")
async def promo_redeem(request: Request, background: BackgroundTasks):
    """Тело: {"code": "REDDIT", "email": "..."}. Ключ уходит только на email."""
    body = await _json_body(request)
    code = str(body.get("code", "")).strip().upper()
    email = str(body.get("email", "")).strip()
    if not _PROMO_CODE_RE.match(code):
        raise HTTPException(status_code=400, detail={"error": "invalid_code", "message": "Неверный промокод"})
    try:
        result, pool, remaining = _promo_issue(request, code, email)
    except HTTPException as exc:
        # Отказ считаем отдельной транзакцией (основная откатилась).
        err = exc.detail.get("error") if isinstance(exc.detail, dict) else ("ip_limit" if exc.status_code == 429 else "error")
        _promo_count(code, f"reject_{err}")
        raise
    _promo_count(code, "redeemed")

    log(f"Promo {pool['name']}/{code}: выдан license_id={result['license_id']} для {_mask_email(email)}, "
        f"осталось {remaining} из {pool['max_uses']}")
    if remaining == 0:
        log(f"Promo {pool['name']}: пул исчерпан — акция завершена.")
    background.add_task(send_license_email, email, result["license_key"], "promo",
                        result["payload"]["expiry"], "promo")
    return {"ok": True, "remaining": remaining}


def _promo_issue(request: Request, code: str, email: str) -> tuple[dict, sqlite3.Row, int]:
    if len(email) > 254 or not _EMAIL_RE.match(email):
        raise HTTPException(status_code=400, detail={"error": "invalid_email", "message": "Укажите корректный email"})
    if email.rsplit("@", 1)[1].lower() in _DISPOSABLE_DOMAINS:
        raise HTTPException(status_code=400, detail={"error": "disposable_email",
                                                     "message": "Одноразовые почтовые ящики не принимаются"})

    rate_limit(f"promo-ip:{client_ip(request)}", limit=3, window_seconds=86400)

    with db_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")  # атомарно: последнюю подписку не получат двое
        pool, reason, _ = _promo_state(conn, code)
        if reason:
            raise HTTPException(status_code=404 if reason == "invalid" else 410,
                                detail={"error": reason, "message": _PROMO_MESSAGES[reason]})
        if conn.execute("SELECT 1 FROM promo_redemptions WHERE email = ? COLLATE NOCASE", (email,)).fetchone():
            raise HTTPException(status_code=409, detail={"error": "already_redeemed",
                                                         "message": "На этот email подарочная подписка уже выдавалась"})
        result = _insert_license(conn, email, "promo", None, "promo", "", days=pool["days"])
        conn.execute(
            "INSERT INTO promo_redemptions (pool, code, email, license_id, created_at) VALUES (?, ?, ?, ?, ?)",
            (pool["name"], code, email.lower(), result["license_id"], time.time()),
        )
        remaining = max(0, pool["max_uses"] - _pool_used(conn, pool["name"]))
    return result, pool, remaining


@app.post("/admin/promo/pool")
async def admin_promo_pool(request: Request, x_admin_token: str = Header(default="")):
    """Создать/изменить акцию. Тело: {"name": "launch", "max_uses": 100, "days": 31,
    "active": true, "note": "..."}. Срока нет: акция идёт, пока не исчерпан пул."""
    _require_admin(x_admin_token)
    body = await _json_body(request)
    name = str(body.get("name", "")).strip().lower()
    if not re.match(r"^[a-z0-9][a-z0-9-]{1,31}$", name):
        raise HTTPException(status_code=400, detail="name: 2–32 символа a–z, 0–9, '-'")
    try:
        max_uses = int(body.get("max_uses", 0))
        days = int(body.get("days", 31))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="max_uses и days — целые числа")
    if not (1 <= max_uses <= 100000 and 1 <= days <= 366):
        raise HTTPException(status_code=400, detail="max_uses 1..100000, days 1..366")
    active = 1 if body.get("active", True) else 0
    note = str(body.get("note") or "")[:200]
    with db_conn() as conn:
        conn.execute(
            "INSERT INTO promo_pools (name, max_uses, days, active, note, created_at) VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(name) DO UPDATE SET max_uses = excluded.max_uses, days = excluded.days, "
            "active = excluded.active, note = excluded.note",
            (name, max_uses, days, active, note, time.time()),
        )
    return {"ok": True, "name": name, "max_uses": max_uses, "days": days, "active": bool(active)}


@app.post("/admin/promo/code")
async def admin_promo_code(request: Request, x_admin_token: str = Header(default="")):
    """Создать/изменить код площадки. Тело: {"code": "REDDIT", "pool": "launch",
    "active": true, "note": "r/unrealengine"}. Своего лимита у кода нет — только пул."""
    _require_admin(x_admin_token)
    body = await _json_body(request)
    code = str(body.get("code", "")).strip().upper()
    pool = str(body.get("pool", "")).strip().lower()
    if not _PROMO_CODE_RE.match(code):
        raise HTTPException(status_code=400, detail="code: 3–32 символа A–Z, 0–9, '-'")
    active = 1 if body.get("active", True) else 0
    note = str(body.get("note") or "")[:200]
    with db_conn() as conn:
        if not conn.execute("SELECT 1 FROM promo_pools WHERE name = ?", (pool,)).fetchone():
            raise HTTPException(status_code=400, detail="Пул не найден — сначала /admin/promo/pool")
        conn.execute(
            "INSERT INTO promo_codes (code, pool, active, note, created_at) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(code) DO UPDATE SET pool = excluded.pool, active = excluded.active, note = excluded.note",
            (code, pool, active, note, time.time()),
        )
    return {"ok": True, "code": code, "pool": pool, "active": bool(active)}


_PROMO_FUNNEL_SQL = """
    SELECT COUNT(*) AS redeemed,
           COALESCE(SUM(l.machine_id IS NOT NULL), 0) AS activated,
           COALESCE(SUM(EXISTS (
               SELECT 1 FROM licenses p
               WHERE p.email = r.email COLLATE NOCASE AND p.payment_provider = 'lava'
                 AND p.created_at >= r.created_at
           )), 0) AS paid,
           COALESCE(SUM(l.revoked = 0 AND l.expiry > :now), 0) AS active_now,
           COALESCE(SUM(l.revoked = 0 AND l.expiry > :now AND l.expiry <= :soon), 0) AS expiring_7d,
           COALESCE(SUM(l.expiry <= :now), 0) AS expired
    FROM promo_redemptions r JOIN licenses l ON l.id = r.license_id
    WHERE r.{col} = :val
"""


def _pct(part: int, whole: int) -> Optional[float]:
    return round(100.0 * part / whole, 1) if whole else None


def _promo_funnel(conn: sqlite3.Connection, col: str, value: str, codes: list[str]) -> dict:
    now = datetime.now(timezone.utc)
    f = dict(conn.execute(_PROMO_FUNNEL_SQL.format(col=col), {
        "val": value, "now": now.strftime(_TS_FMT), "soon": (now + timedelta(days=7)).strftime(_TS_FMT),
    }).fetchone())
    marks = ",".join("?" * len(codes)) or "''"
    views = conn.execute(f"SELECT COALESCE(SUM(n), 0) FROM promo_daily WHERE metric = 'view' AND code IN ({marks})",
                         codes).fetchone()[0]
    rejects = {
        r["metric"][len("reject_"):]: r["n"]
        for r in conn.execute(
            f"SELECT metric, SUM(n) AS n FROM promo_daily WHERE metric LIKE 'reject\\_%' ESCAPE '\\' "
            f"AND code IN ({marks}) GROUP BY metric ORDER BY n DESC", codes)
    }
    f.update(views=views, rejects=rejects,
             view_to_redeem_pct=_pct(f["redeemed"], views),
             redeem_to_activate_pct=_pct(f["activated"], f["redeemed"]),
             redeem_to_paid_pct=_pct(f["paid"], f["redeemed"]))
    return f


@app.post("/admin/promo/stats")
async def admin_promo_stats(request: Request, x_admin_token: str = Header(default="")):
    """Статистика акции. Тело (необязательно): {"days": 14} — глубина разбивки по дням.

    Воронка по акции и по каждому коду площадки:
      views (заходы на страницу) -> redeemed (выдано) -> activated (активировано
      в приложении) -> paid (тот же email потом купил подписку через Lava);
    плюс отказы по причинам, активные/истекающие/истёкшие подарки и динамика по дням.
    """
    _require_admin(x_admin_token)
    try:
        body = await request.json()
    except Exception:
        body = {}
    try:
        days = max(1, min(90, int((body or {}).get("days", 14))))
    except (TypeError, ValueError, AttributeError):
        days = 14
    since = (datetime.now(timezone.utc) - timedelta(days=days - 1)).strftime("%Y-%m-%d")

    pools, codes, daily = [], [], {}
    with db_conn() as conn:
        all_codes = conn.execute("SELECT * FROM promo_codes ORDER BY created_at").fetchall()
        for p in conn.execute("SELECT * FROM promo_pools ORDER BY created_at").fetchall():
            pool_codes = [c["code"] for c in all_codes if c["pool"] == p["name"]]
            f = _promo_funnel(conn, "pool", p["name"], pool_codes)
            pools.append({"name": p["name"], "active": bool(p["active"]), "days": p["days"],
                          "max_uses": p["max_uses"], "remaining": max(0, p["max_uses"] - f["redeemed"]),
                          "note": p["note"], **f})
        for c in all_codes:
            f = _promo_funnel(conn, "code", c["code"], [c["code"]])
            codes.append({"code": c["code"], "pool": c["pool"], "active": bool(c["active"]), "note": c["note"], **f})

        for r in conn.execute("SELECT day, code, n FROM promo_daily WHERE metric = 'view' AND day >= ?", (since,)):
            daily.setdefault((r["day"], r["code"]), {"views": 0, "redeemed": 0})["views"] += r["n"]
        for r in conn.execute(
            "SELECT date(created_at, 'unixepoch') AS day, code, COUNT(*) AS n FROM promo_redemptions "
            "WHERE date(created_at, 'unixepoch') >= ? GROUP BY day, code", (since,)
        ):
            daily.setdefault((r["day"], r["code"]), {"views": 0, "redeemed": 0})["redeemed"] += r["n"]

    return {
        "generated_at": datetime.now(timezone.utc).strftime(_TS_FMT),
        "pools": pools,
        "codes": codes,
        "daily": [{"day": d, "code": c, **v} for (d, c), v in sorted(daily.items())],
    }


@app.post("/license/lost")
async def license_lost(request: Request, background: BackgroundTasks, email: Optional[str] = Query(None)):
    """'Забыл ключ?' — повторно отправляет актуальный ключ на email.

    Тело: {"email": "..."} (query ?email= оставлен для закешированных версий сайта).

    Ответ всегда одинаковый ({"ok": true}) — есть лицензия или нет, — чтобы
    по ответу нельзя было проверять, какие email покупали Pixie. Лимиты по IP
    и по адресу не дают использовать эндпоинт для рассылки писем на чужой
    ящик (иначе Яндекс может заблокировать ящик отправки за спам).
    """
    if not email:
        try:
            body = await request.json()
        except Exception:
            body = None
        email = str((body or {}).get("email", "")) if isinstance(body, dict) else ""
    email = email.strip()
    if not email or "@" not in email or len(email) > 254:
        raise HTTPException(status_code=400, detail="Укажите корректный email")

    rate_limit(f"lost-ip:{client_ip(request)}", limit=5, window_seconds=3600)
    rate_limit(f"lost-email:{email.lower()}", limit=3, window_seconds=86400)

    row = find_latest_license_by_email(email)
    if row:
        background.add_task(send_license_email, email, row["license_key"], row["plan"], row["expiry"], "resend")
    return {"ok": True}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
