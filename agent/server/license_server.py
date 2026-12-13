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
    POST /license/validate      — проверка отзыва ключа (ключ в JSON-теле)
    POST /license/activate      — привязка ключа к устройству (первая активация в клиенте)
    POST /license/reset-machine — снять привязку для переноса на другой ПК (X-Admin-Token)
    POST /license/revoke        — отозвать ключ (X-Admin-Token, JSON-тело)
    POST /license/lost          — "забыл ключ": повторно высылает на email
                                    существующий актуальный ключ (по email)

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

from fastapi import FastAPI, Header, HTTPException, Query, Request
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
# Ключ, заданный в кабинете Lava для вебхука (приходит в заголовке X-Api-Key).
LAVA_WEBHOOK_SECRET = os.environ.get("LAVA_WEBHOOK_SECRET", "")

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
    version="1.0",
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
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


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


init_db()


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


def generate_license(email: str, plan: str, machine_id: Optional[str] = None,
                      payment_provider: str = "", payment_txn_id: str = "") -> dict:
    if plan not in PLAN_DAYS:
        raise ValueError(f"Неизвестный план: {plan}")

    now = datetime.now(timezone.utc)
    expiry = now + timedelta(days=PLAN_DAYS[plan])
    user_id = str(uuid.uuid4())

    payload = {
        "user_id": user_id,
        "email": email,
        "plan": plan,
        "issued_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "expiry": expiry.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "features": PRO_ALL,
        "machine_id": machine_id,
    }
    license_key = sign_license_payload(payload)

    with db_conn() as conn:
        conn.execute(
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

    return {"license_key": license_key, "pixie_uri": f"pixie://license/{license_key}", "payload": payload}


def find_latest_license_by_email(email: str) -> Optional[sqlite3.Row]:
    with db_conn() as conn:
        row = conn.execute(
            "SELECT * FROM licenses WHERE email = ? AND revoked = 0 ORDER BY created_at DESC LIMIT 1",
            (email,),
        ).fetchone()
        return row


def find_license_by_any_key(key: str) -> Optional[sqlite3.Row]:
    """Ищет лицензию по исходному ключу (из письма/success.html) или по привязанному."""
    with db_conn() as conn:
        return conn.execute(
            "SELECT * FROM licenses WHERE license_key = ? OR bound_key = ? LIMIT 1",
            (key, key),
        ).fetchone()


def is_key_in_revoked_list(key: str) -> bool:
    with db_conn() as conn:
        return conn.execute(
            "SELECT 1 FROM revoked_keys WHERE license_key = ?", (key,)
        ).fetchone() is not None


def find_license_by_order_id(order_id: str) -> Optional[sqlite3.Row]:
    """Ищет лицензию по payment_txn_id (order_id платёжного провайдера).

    Используется страницей success.html на сайте: сразу после оплаты
    провайдер редиректит пользователя на сайт с ?order_id=..., и сайт
    дёргает этот эндпоинт, чтобы показать ключ прямо в браузере — это
    ОСНОВНОЙ канал получения ключа, email лишь дублирует его.
    """
    if not order_id:
        return None
    with db_conn() as conn:
        row = conn.execute(
            "SELECT * FROM licenses WHERE payment_txn_id = ? AND payment_txn_id <> '' "
            "ORDER BY created_at DESC LIMIT 1",
            (order_id,),
        ).fetchone()
        return row


def find_license_by_provider_txn(provider: str, txn_id: str) -> Optional[sqlite3.Row]:
    """Уже выданная лицензия по этому платежу (для идемпотентности вебхуков)."""
    if not txn_id:
        return None
    with db_conn() as conn:
        return conn.execute(
            "SELECT * FROM licenses WHERE payment_provider = ? AND payment_txn_id = ? LIMIT 1",
            (provider, txn_id),
        ).fetchone()



def revoke_license_by_key(license_key: str) -> bool:
    with db_conn() as conn:
        cur = conn.execute(
            "UPDATE licenses SET revoked = 1 WHERE license_key = ? OR bound_key = ?",
            (license_key, license_key),
        )
        return cur.rowcount > 0


def log_webhook_event(provider: str, payload: dict) -> None:
    with db_conn() as conn:
        conn.execute(
            "INSERT INTO webhook_events (provider, payload, received_at) VALUES (?, ?, ?)",
            (provider, json.dumps(payload, ensure_ascii=False), time.time()),
        )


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

def send_license_email(email: str, license_key: str, plan: str, expiry: str) -> bool:
    """Отправляет письмо с ключом через SMTP Яндекса (SSL, порт 465).

    Это ДУБЛИРУЮЩИЙ канал: основной способ получить ключ — страница
    success.html на сайте сразу после оплаты (GET /license/by-order).
    Письмо нужно на случай, если пользователь закрыл вкладку браузера.
    """
    if not SMTP_USER or not SMTP_PASSWORD:
        print(f"[license_server] SMTP не настроен — ключ для {email}: {license_key}")
        return False

    subject = "Your Pixie Pro license key"
    body = (
        f"Thanks for purchasing Pixie Pro ({plan})!\n\n"
        f"Your license key:\n{license_key}\n\n"
        f"Click to auto-apply (Windows, after installing Pixie):\n"
        f"pixie://license/{license_key}\n\n"
        f"Or paste the key manually into the Pixie activation window.\n\n"
        f"Valid until: {expiry}\n\n"
        f"Lost this email? Use the 'Lost key?' page on the website with this email address.\n"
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
        return True
    except Exception as exc:
        print(f"[license_server] Ошибка отправки email через SMTP: {exc}")
        return False



# ---------------------------------------------------------------------------
# Webhook signature verification
# ---------------------------------------------------------------------------

def _verify_lava_api_key(header_value: str) -> None:
    """Lava.top аутентифицирует вебхук ключом, который продавец сам задал в
    кабинете (Интеграции → API → вебхук → «API key вашего сервиса»): Lava
    присылает его в заголовке X-Api-Key. HMAC-подписи у Lava нет
    (https://developers.lava.top/ru).

    Fail-closed: пока LAVA_WEBHOOK_SECRET не задан, вебхук не принимается
    (503 — Lava повторит доставку позже), иначе любой мог бы получить ключ.
    """
    if not LAVA_WEBHOOK_SECRET:
        raise HTTPException(status_code=503, detail="Webhook is not configured")
    if not hmac.compare_digest((header_value or "").encode(), LAVA_WEBHOOK_SECRET.encode()):
        raise HTTPException(status_code=401, detail="Invalid X-Api-Key")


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
_LAVA_REVOKE_EVENTS = {"refund.success", "chargeback.initiated"}


@app.post("/webhook/lava")
async def webhook_lava(request: Request, x_api_key: str = Header(default="")):
    """Вебхук Lava.top. Формат событий — https://developers.lava.top/ru:

    - payment.* / subscription.*: плоский camelCase — eventType, contractId,
      parentContractId, buyer{email}, product{id,title}, amount, currency, status;
    - refund.success / chargeback.initiated: конверт {event_id, event_type,
      created_at, data{customer_email, product{product_id, ...}, ...}}.

    Lava считает доставку успешной только при 2xx за 10 с и иначе повторяет
    до ~20 раз, поэтому на неизвестные/неинтересные события отвечаем 200.
    Выдача идемпотентна по contractId (у повторов тот же contractId).
    Сырое тело всегда пишется в webhook_events — по нему сверяется формат.
    """
    _verify_lava_api_key(x_api_key)
    raw_body = await request.body()
    try:
        data = json.loads(raw_body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(status_code=400, detail="Invalid JSON body")
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Invalid JSON body")
    log_webhook_event("lava", data)

    event = str(data.get("eventType") or data.get("event_type") or "").strip()
    body = data["data"] if isinstance(data.get("data"), dict) else data
    buyer = body.get("buyer") if isinstance(body.get("buyer"), dict) else {}
    product = body.get("product") if isinstance(body.get("product"), dict) else {}
    email = str(buyer.get("email") or body.get("customer_email") or body.get("email") or "").strip()
    product_id = str(product.get("id") or product.get("product_id") or body.get("productId") or "").strip()
    title = str(product.get("title") or product.get("name") or product.get("product_name") or "")

    if event in _LAVA_PAID_EVENTS:
        # Уникальный ID платежа: contractId (у продления — свой contractId,
        # parentContractId указывает на исходную подписку). Если его нет —
        # хэш тела: повторы доставки приходят с тем же телом.
        txn_id = str(body.get("contractId") or body.get("invoiceId") or body.get("id") or "").strip()
        if not txn_id:
            txn_id = "body-" + hashlib.sha256(raw_body).hexdigest()[:32]
        if not email:
            print(f"[license_server] Lava {event}: нет email в теле, ключ не выдан (txn={txn_id})")
            return JSONResponse({"ok": True, "skipped": "no buyer email"})
        if find_license_by_provider_txn("lava", txn_id):
            return JSONResponse({"ok": True, "duplicate": True})

        plan = _lava_plan_for_product(product_id, title)
        if plan is None:
            # Деньги получены — ключ выдаём в любом случае, но громко логируем,
            # чтобы добавить продукт в LAVA_PRODUCT_PLANS.
            plan = "monthly"
            print(f"[license_server] ВНИМАНИЕ: неизвестный продукт Lava id={product_id!r} "
                  f"title={title!r} — выдан monthly. Добавьте его в LAVA_PRODUCT_PLANS.")

        result = generate_license(email=email, plan=plan, payment_provider="lava", payment_txn_id=txn_id)
        send_license_email(email, result["license_key"], plan, result["payload"]["expiry"])
        return JSONResponse({"ok": True, "plan": plan})

    if event in _LAVA_REVOKE_EVENTS:
        # Возврат/чарджбэк — отзываем актуальную Lava-лицензию этого покупателя.
        revoked = 0
        if email:
            with db_conn() as conn:
                row = conn.execute(
                    "SELECT id FROM licenses WHERE email = ? AND payment_provider = 'lava' AND revoked = 0 "
                    "ORDER BY created_at DESC LIMIT 1",
                    (email,),
                ).fetchone()
                if row:
                    conn.execute("UPDATE licenses SET revoked = 1 WHERE id = ?", (row["id"],))
                    revoked = 1
        print(f"[license_server] Lava {event}: email={email!r} отозвано лицензий: {revoked}")
        return JSONResponse({"ok": True, "revoked": revoked})

    # payment.failed, subscription.recurring.payment.failed, subscription.cancelled
    # и любые новые типы: ничего не делаем (при отмене подписки лицензия просто
    # доживает до своего expiry), но обязательно 200.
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
async def license_generate(request: Request, x_admin_token: str = Header(default="")):
    """Ручная выдача ключа (поддержка/тесты).
    Тело: {"email": "...", "plan": "monthly|yearly|lifetime", "machine_id": null}"""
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
    send_license_email(email, result["license_key"], plan, result["payload"]["expiry"])
    return result


@app.post("/license/revoke")
async def license_revoke(request: Request, x_admin_token: str = Header(default="")):
    """Отзыв ключа. Тело: {"key": "<исходный или привязанный ключ>"}"""
    _require_admin(x_admin_token)
    key = str((await _json_body(request)).get("key", "")).strip()
    if not key:
        raise HTTPException(status_code=400, detail="Нужен key")
    ok = revoke_license_by_key(key)
    if not ok:
        raise HTTPException(status_code=404, detail="Ключ не найден")
    return {"revoked": True}


def _validate_key(key: str) -> dict:
    """Общая логика проверки ключа для GET и POST /license/validate."""
    if is_key_in_revoked_list(key):
        return {"valid": False, "reason": "Лицензия перенесена на другое устройство"}
    row = find_license_by_any_key(key)
    if not row:
        return {"valid": False, "reason": "Ключ не найден в базе"}
    if row["revoked"]:
        return {"valid": False, "reason": "Ключ отозван"}
    expiry_dt = datetime.strptime(row["expiry"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    if expiry_dt < datetime.now(timezone.utc):
        return {"valid": False, "reason": "Срок действия истёк", "expiry": row["expiry"]}
    return {"valid": True, "email": row["email"], "plan": row["plan"], "expiry": row["expiry"]}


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
        if row["bound_key"]:
            conn.execute(
                "INSERT OR IGNORE INTO revoked_keys (license_key, revoked_at) VALUES (?, ?)",
                (row["bound_key"], time.time()),
            )
        conn.execute(
            "UPDATE licenses SET machine_id = NULL, bound_key = NULL, activated_at = NULL WHERE id = ?",
            (row["id"],),
        )
    return {"reset": True, "email": email}


@app.get("/license/by-order")
def license_by_order(request: Request, order_id: str = Query(...)):
    """Публичный эндпоинт: получить ключ по order_id платёжного провайдера.

    ЭТО ОСНОВНОЙ канал доставки ключа. Флоу:
      1. Пользователь оплачивает на Lava.top с order_id в metadata.
      2. Провайдер шлёт вебхук на сервер -> generate_license(payment_txn_id=order_id).
      3. Провайдер редиректит браузер пользователя на
         https://pixie-ai.pro/success.html?order_id=...
      4. success.html дёргает этот эндпоинт и показывает ключ прямо на странице.

    Не считается секретом — order_id непредсказуем (генерируется платёжным
    провайдером/фронтендом при создании заказа) и известен только покупателю,
    только что совершившему оплату по этой ссылке.

    Пустой/короткий order_id отклоняется; лимит по IP защищает от перебора
    (success.html опрашивает раз в несколько секунд — в лимит укладывается).
    """
    order_id = order_id.strip()
    if len(order_id) < 6:
        raise HTTPException(status_code=400, detail="Некорректный order_id")
    rate_limit(f"by-order:{client_ip(request)}", limit=60, window_seconds=600)
    row = find_license_by_order_id(order_id)
    if not row:
        return JSONResponse(
            {"ready": False, "reason": "Платёж пока не обработан. Подождите несколько секунд и обновите страницу."},
            status_code=202,
        )
    return {
        "ready": True,
        "license_key": row["license_key"],
        "pixie_uri": f"pixie://license/{row['license_key']}",
        "email": row["email"],
        "plan": row["plan"],
        "expiry": row["expiry"],
    }


@app.post("/license/lost")
async def license_lost(request: Request, email: Optional[str] = Query(None)):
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
        send_license_email(email, row["license_key"], row["plan"], row["expiry"])
    return {"ok": True}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
