"""Скрипт для создания GitHub Release v1.2.7 через API.

Используется, когда gh CLI не установлен.
Требует: GITHUB_TOKEN в переменной окружения или в файле .env.

Запуск: python _release_v127.py
"""

import os
import sys
import json
import urllib.request
import urllib.error

REPO = "PixieAIassistant/voice-assistant-for-ue5"  # владелец/репо
TAG = "v1.2.7"
TITLE = "Pixie AI v1.2.7"
NOTES = (
    "Release v1.2.7: Control Panel GUI, Zero Phantom Processes exit, "
    "--uninstall feature, ScanCodes keyboard support."
)
EXE_PATH = os.path.join(os.path.dirname(__file__), "dist", "Pixie", "Pixie.exe")


def main():
    token = os.environ.get("GITHUB_TOKEN") or ""
    if not token:
        # Попробуем прочитать из .env
        env_path = os.path.join(os.path.dirname(__file__), ".env")
        if os.path.isfile(env_path):
            with open(env_path, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line.startswith("GITHUB_TOKEN="):
                        token = line.split("=", 1)[1].strip().strip('"').strip("'")
                        break
    if not token:
        print("❌ GITHUB_TOKEN не найден. Укажи в .env или переменной окружения.")
        sys.exit(1)

    # 1. Создаём релиз
    release_data = {
        "tag_name": TAG,
        "name": TITLE,
        "body": NOTES,
        "draft": False,
        "prerelease": False,
    }
    req = urllib.request.Request(
        f"https://api.github.com/repos/{REPO}/releases",
        data=json.dumps(release_data).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/vnd.github.v3+json",
            "User-Agent": "Pixie-Release-Script/1.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req) as resp:
            result = json.loads(resp.read().decode("utf-8"))
            release_id = result["id"]
            upload_url = result["upload_url"].replace("{?name,label}", f"?name=Pixie.exe")
            print(f"✅ Релиз создан: {result['html_url']}")
    except urllib.error.HTTPError as e:
        print(f"❌ Ошибка создания релиза: {e.code} {e.reason}")
        print(e.read().decode())
        sys.exit(1)

    # 2. Загружаем Pixie.exe
    if not os.path.isfile(EXE_PATH):
        print(f"❌ Файл не найден: {EXE_PATH}")
        print("   Сборка ещё не завершена? Запусти pyinstaller --clean Pixie.spec сначала.")
        sys.exit(1)

    exe_size = os.path.getsize(EXE_PATH)
    print(f"📦 Загружаю Pixie.exe ({exe_size / 1024 / 1024:.1f} MB)...")

    with open(EXE_PATH, "rb") as f:
        exe_data = f.read()

    upload_req = urllib.request.Request(
        upload_url,
        data=exe_data,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/octet-stream",
            "Accept": "application/vnd.github.v3+json",
            "User-Agent": "Pixie-Release-Script/1.0",
            "Content-Length": str(len(exe_data)),
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(upload_req) as resp:
            upload_result = json.loads(resp.read().decode("utf-8"))
            print(f"✅ Файл загружен: {upload_result.get('browser_download_url', '?')}")
    except urllib.error.HTTPError as e:
        print(f"❌ Ошибка загрузки файла: {e.code} {e.reason}")
        print(e.read().decode())
        sys.exit(1)

    print(f"\n🎉 Релиз {TAG} опубликован!")


if __name__ == "__main__":
    main()