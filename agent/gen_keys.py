"""
gen_keys.py: one-time generation of an RSA key pair (2048 bits) for Pixie licenses.

Usage:
    python gen_keys.py

Output:
    private_key.pem  — KEEP ONLY ON THE VPS / in a password manager. Do NOT commit to git!
    public_key.pem   — paste into licensing.py (PUBLIC_KEY_PEM); the built exe reads only the embedded key.

After generating:
1. Copy the contents of public_key.pem into licensing.py (the PUBLIC_KEY_PEM variable)
   (a public_key.pem file next to licensing.py is only used when running from source).
2. Upload private_key.pem to the VPS into the server/ folder (for license_server.py), or
   use it locally only for generating test keys with issue_license.py.
3. Add private_key.pem and any *.pem with a private key to .gitignore.
"""

from __future__ import annotations

import sys
from pathlib import Path

try:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
except ImportError:
    print("Установите зависимость: pip install cryptography")
    sys.exit(1)

BASE_DIR = Path(__file__).resolve().parent
PRIVATE_PATH = BASE_DIR / "private_key.pem"
PUBLIC_PATH = BASE_DIR / "public_key.pem"


def main() -> None:
    if PRIVATE_PATH.exists() or PUBLIC_PATH.exists():
        answer = input(
            "Файлы ключей уже существуют. Перезаписать? Это СЛОМАЕТ все ранее выданные лицензии! (yes/no): "
        )
        if answer.strip().lower() != "yes":
            print("Отменено.")
            return

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_key = private_key.public_key()

    private_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    public_pem = public_key.public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )

    PRIVATE_PATH.write_bytes(private_pem)
    PUBLIC_PATH.write_bytes(public_pem)

    print(f"✅ Приватный ключ сохранён: {PRIVATE_PATH}")
    print(f"✅ Публичный ключ сохранён: {PUBLIC_PATH}")
    print("\n⚠️  ВАЖНО:")
    print("  - private_key.pem НЕЛЬЗЯ коммитить в git и НЕЛЬЗЯ класть в .exe.")
    print("  - Перенесите private_key.pem на VPS (для agent/server/license_server.py) и удалите локальную копию")
    print("    (или храните в менеджере паролей).")
    print("  - Содержимое public_key.pem вставьте в licensing.py -> PUBLIC_KEY_PEM,")
    print("    (файл рядом с licensing.py работает только при запуске из исходников, не в exe).")


if __name__ == "__main__":
    main()
