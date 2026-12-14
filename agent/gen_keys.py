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
    print("Install the dependency: pip install cryptography")
    sys.exit(1)

BASE_DIR = Path(__file__).resolve().parent
PRIVATE_PATH = BASE_DIR / "private_key.pem"
PUBLIC_PATH = BASE_DIR / "public_key.pem"


def main() -> None:
    if PRIVATE_PATH.exists() or PUBLIC_PATH.exists():
        answer = input(
            "Key files already exist. Overwrite? This BREAKS every license issued so far! (yes/no): "
        )
        if answer.strip().lower() != "yes":
            print("Cancelled.")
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

    print(f"✅ Private key saved: {PRIVATE_PATH}")
    print(f"✅ Public key saved: {PUBLIC_PATH}")
    print("\n⚠️  IMPORTANT:")
    print("  - private_key.pem must NOT be committed to git and must NOT go into the .exe.")
    print("  - Move private_key.pem to the VPS (for agent/server/license_server.py) and delete the local copy")
    print("    (or keep it in a password manager).")
    print("  - Paste the contents of public_key.pem into licensing.py -> PUBLIC_KEY_PEM,")
    print("    (a file next to licensing.py only works when running from source, not in the exe).")


if __name__ == "__main__":
    main()
