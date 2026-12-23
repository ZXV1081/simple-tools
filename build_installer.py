#!/usr/bin/env python3
"""Сборка установщика в один exe через PyInstaller.

Запуск:  python build_installer.py
Или:     build_installer.bat
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SKIP_DIRS = {"build", "dist", "__pycache__", "data", ".git", ".idea"}
APP_NAME = "ToolsInstaller"


def find_tools() -> list[Path]:
    out = []
    for p in sorted(ROOT.iterdir(), key=lambda x: x.name.lower()):
        if not p.is_dir() or p.name in SKIP_DIRS or p.name.startswith("."):
            continue
        if any(p.glob("*.py")):
            out.append(p)
    return out


def main() -> int:
    if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    # чистим прошлую сборку от лишних данных
    for d in ("build", "dist"):
        shutil.rmtree(ROOT / d, ignore_errors=True)

    tools = find_tools()
    if not tools:
        print("❌ Утилиты не найдены рядом со скриптом.", file=sys.stderr)
        return 1

    args = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm",
        "--onefile",
        "--windowed",
        "--uac-admin",          # запрос прав администратора при запуске (UAC)
        "--name", APP_NAME,
        "--distpath", str(ROOT / "dist"),
        "--workpath", str(ROOT / "build"),
        "--specpath", str(ROOT / "build"),
    ]
    for t in tools:
        # данные кладём в data/<имя>, чтобы установщик находил их через _MEIPASS
        args += ["--add-data", f"{t};data/{t.name}"]
        print(f"  + {t.name}")
    args.append(str(ROOT / "installer.py"))

    print("Запуск PyInstaller…")
    rc = subprocess.run(args, cwd=ROOT).returncode
    if rc != 0:
        print(f"❌ PyInstaller завершился с кодом {rc}", file=sys.stderr)
        return rc

    exe = ROOT / "dist" / f"{APP_NAME}.exe"
    if exe.exists():
        size = exe.stat().st_size / (1024 * 1024)
        print(f"\n✅ Готово: {exe}  ({size:.1f} МБ)")
        return 0
    print(f"❌ Не найден {exe}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
