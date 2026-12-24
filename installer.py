#!/usr/bin/env python3
"""Установщик утилит (Tools).

Либо просто запустите:  python installer.py
Либо собранная версия:  ToolsInstaller.exe

Команды:
  (без аргументов)     — GUI установщика
  --uninstall          — удалить установленные утилиты
  --dir <папка>        — явно указать папку установки (для GUI)
"""

from __future__ import annotations

import os
import re
import queue
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import tkinter as tk
from tkinter import ttk, filedialog, messagebox

APP_NAME = "Tools"
APP_DISPLAY = "Tools Utilities"
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\Tools"
START_MENU_GROUP = "Tools"

IS_WINDOWS = os.name == "nt"
NO_WINDOW = 0x08000000 if IS_WINDOWS else 0  # CREATE_NO_WINDOW

# Папки, которые никогда не являются утилитами
SKIP_DIRS = {"build", "dist", "__pycache__", "data", ".git", ".idea", "__pycache__"}


# ============================================================
#  ПУТИ
# ============================================================

def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def base_dir() -> Path:
    """Корень: папка рядом с exe (frozen) или папка скрипта."""
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parent


def data_root() -> Path:
    """Папка с утилитами: внутри сборки — data/, при запуске из исходников — сама папка."""
    if is_frozen():
        return base_dir() / "data"
    return base_dir()


def default_install_dir() -> Path:
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return Path(local) / APP_NAME
    return Path.home() / "AppData" / "Local" / APP_NAME


def program_files_dir() -> Path:
    pf = os.environ.get("ProgramFiles", r"C:\Program Files")
    return Path(pf) / APP_NAME


def desktop_dir() -> Path:
    for name in ("Desktop", "Рабочий стол"):
        p = Path.home() / name
        if p.exists():
            return p
    for od in ("OneDrive/Desktop", "OneDrive/Рабочий стол"):
        p = Path.home() / od
        if p.exists():
            return p
    return Path.home()


def start_menu_dir() -> Path:
    appdata = os.environ.get("APPDATA")
    if appdata:
        return (Path(appdata) / "Microsoft" / "Windows" / "Start Menu"
                / "Programs" / START_MENU_GROUP)
    return Path.home() / START_MENU_GROUP


# ============================================================
#  ОБНАРУЖЕНИЕ УТИЛИТ
# ============================================================

def _first_doc_line(py_file: Path) -> str:
    try:
        head = py_file.read_text(encoding="utf-8", errors="ignore")[:600]
    except Exception:
        return ""
    m = re.search(r'"""(.*?)"""', head, re.S)
    if not m:
        return ""
    lines = [ln.strip() for ln in m.group(1).splitlines() if ln.strip()]
    return lines[0] if lines else ""


def discover_tools() -> list[dict]:
    """Находит подпапки с *.py — это и есть утилиты."""
    root = data_root()
    result = []
    if not root.exists():
        return result
    for p in sorted(root.iterdir(), key=lambda x: x.name.lower()):
        if not p.is_dir() or p.name in SKIP_DIRS or p.name.startswith("."):
            continue
        pys = sorted(p.glob("*.py"))
        if not pys:
            continue
        bat = p / f"{p.name}.bat"
        result.append({
            "name": p.name,
            "src": p,
            "desc": _first_doc_line(pys[0]),
            "launcher": bat if bat.exists() else pys[0],
        })
    return result


# ============================================================
#  ЯРЛЫКИ / РЕЕСТР / КОПИРОВАНИЕ
# ============================================================

def _ps_escape(s: str) -> str:
    return str(s).replace("'", "''")


def make_shortcut(lnk_path: Path, target: Path, args: str = "",
                  workdir: str = "") -> None:
    lnk_path.parent.mkdir(parents=True, exist_ok=True)
    if workdir == "":
        workdir = str(target.parent)
    ps = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$s = $ws.CreateShortcut('{_ps_escape(lnk_path)}'); "
        f"$s.TargetPath = '{_ps_escape(target)}'; "
        f"$s.Arguments = '{_ps_escape(args)}'; "
        f"$s.WorkingDirectory = '{_ps_escape(workdir)}'; "
        "$s.Save()"
    )
    r = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
        capture_output=True, text=True, creationflags=NO_WINDOW,
    )
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout or "powershell failed").strip())


def remove_path(path: Path) -> None:
    try:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path, ignore_errors=True)
        elif path.exists():
            path.unlink()
    except Exception:
        pass


def remove_shortcut(name: str) -> None:
    remove_path(desktop_dir() / f"{name}.lnk")
    remove_path(start_menu_dir() / f"{name}.lnk")


def reg_write_uninstall(install_dir: Path) -> None:
    if not IS_WINDOWS:
        return
    try:
        import winreg
        key = winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY,
                                 0, winreg.KEY_SET_VALUE)
        with key:
            winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, APP_DISPLAY)
            winreg.SetValueEx(key, "Publisher", 0, winreg.REG_SZ, APP_DISPLAY)
            winreg.SetValueEx(key, "InstallLocation", 0, winreg.REG_SZ,
                              str(install_dir))
            winreg.SetValueEx(
                key, "UninstallString", 0, winreg.REG_SZ,
                f'"{install_dir / "Uninstall.exe"}" --uninstall')
            winreg.SetValueEx(key, "NoModify", 0, winreg.REG_DWORD, 1)
            winreg.SetValueEx(key, "NoRepair", 0, winreg.REG_DWORD, 1)
    except Exception:
        pass


def reg_delete_uninstall() -> None:
    if not IS_WINDOWS:
        return
    try:
        import winreg
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY)
    except FileNotFoundError:
        pass
    except Exception:
        pass


def copy_tools(selected: list[dict], install_dir: Path, log) -> None:
    from shutil import ignore_patterns
    ign = ignore_patterns("__pycache__", "*.pyc", "*.pyo")
    for t in selected:
        dst = install_dir / t["name"]
        log(f"  Копирую {t['name']} → {dst}")
        shutil.copytree(t["src"], dst, dirs_exist_ok=True, ignore=ign)


def copy_uninstaller(install_dir: Path) -> bool:
    """Кладёт копию установщика рядом с утилитами для пункта «Удалить»."""
    if not is_frozen():
        return False
    src = Path(sys.executable)
    if not src.exists():
        return False
    try:
        shutil.copy2(src, install_dir / "Uninstall.exe")
        return True
    except Exception:
        return False


def self_delete_later(path: Path) -> None:
    """Отложенное удаление папки (нужно, когда exe лежит внутри неё)."""
    target = str(path)
    script = (
        f'ping 127.0.0.1 -n 4 >nul & '
        f'rmdir /s /q "{target}"'
    )
    subprocess.Popen(["cmd", "/c", script],
                     creationflags=(subprocess.DETACHED_PROCESS
                                    | subprocess.CREATE_NEW_PROCESS_GROUP),
                     close_fds=True)


# ============================================================
#  PATH (автодобавление утилит)
# ============================================================

def _read_user_path() -> str:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            val, _ = winreg.QueryValueEx(k, "Path")
            return val or ""
    except FileNotFoundError:
        return ""
    except Exception:
        return ""


def _write_user_path(value: str) -> None:
    import winreg
    key = winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, "Environment",
                             0, winreg.KEY_SET_VALUE)
    with key:
        winreg.SetValueEx(key, "Path", 0, winreg.REG_EXPAND_SZ, value)


def _broadcast_env_change() -> None:
    """Даёт новым консолям подхватить обновлённый PATH.

    Используем SendMessageTimeout, а не SendMessage: обычный broadcast
    с HWND_BROADCAST может навсегда зависнуть, если какое-то окно
    не отвечает на WM_SETTINGCHANGE.
    """
    if not IS_WINDOWS:
        return
    try:
        import ctypes
        HWND_BROADCAST = 0xFFFF
        WM_SETTINGCHANGE = 0x1A
        SMTO_ABORTIFHUNG = 0x0002
        ctypes.windll.user32.SendMessageTimeoutW(
            HWND_BROADCAST, WM_SETTINGCHANGE, 0,
            "Environment", SMTO_ABORTIFHUNG, 5000, None)
    except Exception:
        pass


def add_to_user_path(folder: Path) -> bool:
    """Добавляет папку в PATH текущего пользователя (HKCU)."""
    if not IS_WINDOWS:
        return False
    target = str(folder)
    current = _read_user_path()
    parts = [p.strip() for p in current.split(";") if p.strip()]
    if any(os.path.normcase(p) == os.path.normcase(target) for p in parts):
        return False   # уже есть
    parts.append(target)
    _write_user_path(";".join(parts))
    _broadcast_env_change()
    return True


def remove_from_user_path(folder: Path) -> bool:
    if not IS_WINDOWS:
        return False
    target = str(folder)
    current = _read_user_path()
    parts = [p.strip() for p in current.split(";") if p.strip()]
    new = [p for p in parts
           if os.path.normcase(p) != os.path.normcase(target)]
    if len(new) == len(parts):
        return False
    _write_user_path(";".join(new))
    _broadcast_env_change()
    return True


def bin_dir(install_dir: Path) -> Path:
    return install_dir / "bin"


def create_path_shims(selected: list[dict], install_dir: Path, log) -> Path:
    """Создаёт в <install>/bin .bat-заглушки: pyhotkey, pyserver, …

    Папка bin добавляется в PATH, поэтому в консоли работает
    просто `pyhotkey` / `pyserver`.
    """
    bd = bin_dir(install_dir)
    bd.mkdir(parents=True, exist_ok=True)
    for t in selected:
        launcher = install_dir / t["name"] / t["launcher"].name
        shim = bd / f"{t['name']}.bat"
        shim.write_text(
            "@echo off\r\n"
            f'call "%~dp0..\\{t["name"]}\\{t["launcher"].name}" %*\r\n',
            encoding="utf-8",
        )
    log(f"  • заглушки в {bd} ({len(selected)} шт.)")
    return bd


# ============================================================
#  УСТАНОВКА / УДАЛЕНИЕ
# ============================================================

def run_install(selected: list[dict], install_dir: Path,
                desktop: bool, startmenu: bool, add_path: bool,
                log) -> None:
    install_dir.mkdir(parents=True, exist_ok=True)
    copy_tools(selected, install_dir, log)

    log("Создаю ярлыки…")
    if desktop:
        dd = desktop_dir()
        for t in selected:
            make_shortcut(dd / f"{t['name']}.lnk",
                          install_dir / t["name"] / t["launcher"].name)
        log(f"  • рабочий стол: {len(selected)} шт.")

    if startmenu:
        sm = start_menu_dir()
        sm.mkdir(parents=True, exist_ok=True)
        for t in selected:
            make_shortcut(sm / f"{t['name']}.lnk",
                          install_dir / t["name"] / t["launcher"].name)
        log(f"  • меню Пуск: {len(selected)} шт.")

    if add_path:
        log("Добавляю в PATH…")
        bd = create_path_shims(selected, install_dir, log)
        if add_to_user_path(bd):
            log(f"  • {bd} добавлен в PATH пользователя")
            log("    (вступит в силу для новых окон консоли)")
        else:
            log("  • PATH уже содержит эту папку")

    if copy_uninstaller(install_dir):
        make_shortcut(start_menu_dir() / "Удалить Tools.lnk",
                      install_dir / "Uninstall.exe", "--uninstall",
                      workdir=str(install_dir))
        reg_write_uninstall(install_dir)
        log("  • пункт удаления в меню Пуск и реестре")


def run_uninstall(log) -> list[str]:
    """Удаляет установленное. Возвращает список имён неудалённого."""
    failed: list[str] = []

    # 1. ярлыки
    for name in [t["name"] for t in discover_tools()] + ["Uninstall Tools"]:
        try:
            remove_shortcut(name)
        except Exception as e:
            failed.append(f"{name}: {e}")
    log("  • ярлыки удалены")

    # 2. реестр
    reg_delete_uninstall()
    log("  • запись в реестре удалена")

    # 3. папки установки (перебираем кандидатов)
    candidates = [default_install_dir(), program_files_dir()]
    for c in candidates:
        if c.exists():
            if remove_from_user_path(bin_dir(c)):
                log(f"  • {bin_dir(c)} убран из PATH")
        if c.exists() and any((c / t["name"]).exists()
                              for t in discover_tools()):
            log(f"  • удаляю {c}")
            if str(c).lower() == str(Path(sys.executable).parent).lower():
                # exe лежит внутри — удаляем после выхода
                self_delete_later(c)
            else:
                shutil.rmtree(c, ignore_errors=True)

    # 4. логи состояния
    return failed


# ============================================================
#  GUI
# ============================================================

def launch_gui(initial_dir: str | None = None) -> None:
    root = tk.Tk()
    root.title(f"Установщик {APP_DISPLAY}")
    root.geometry("620x520")
    root.minsize(560, 460)
    root.configure(bg="#f0f2f5")

    q: queue.Queue = queue.Queue()
    tools = discover_tools()

    state = {
        "desktop": tk.BooleanVar(value=True),     # галочки по умолчанию ВКЛ
        "startmenu": tk.BooleanVar(value=True),
        "add_path": tk.BooleanVar(value=True),    # добавлять в PATH
        "preset": tk.StringVar(value="local"),    # local | program_files | custom
        "install_dir": tk.StringVar(
            value=initial_dir or str(default_install_dir())),
        "components": {t["name"]: tk.BooleanVar(value=True) for t in tools},
    }

    # ---------- логирование в очередь ----------
    def log(msg: str) -> None:
        q.put(msg)

    # ---------- меню с выдвижными окнами ----------
    menubar = tk.Menu(root, tearoff=0)

    m_file = tk.Menu(menubar, tearoff=0)
    m_file.add_command(label="Выход", command=root.destroy)
    menubar.add_cascade(label="Файл", menu=m_file)

    m_opts = tk.Menu(menubar, tearoff=0)
    m_opts.add_checkbutton(label="Ярлык на рабочем столе",
                           variable=state["desktop"], onvalue=True,
                           offvalue=False)
    m_opts.add_checkbutton(label="Ярлык в меню Пуск",
                           variable=state["startmenu"], onvalue=True,
                           offvalue=False)
    m_opts.add_checkbutton(label="Добавлять утилиты в PATH (команды pyhotkey, pyserver)",
                           variable=state["add_path"], onvalue=True,
                           offvalue=False)
    m_opts.add_separator()
    m_opts.add_checkbutton(label="Папка: локальная (без админа)",
                           variable=state["preset"], onvalue="local",
                           offvalue="local",
                           command=lambda: set_preset("local"))
    m_opts.add_checkbutton(label="Папка: Program Files (нужны права)",
                           variable=state["preset"], onvalue="program_files",
                           offvalue="program_files",
                           command=lambda: set_preset("program_files"))
    m_opts.add_checkbutton(label="Папка: выбрать свою…",
                           variable=state["preset"], onvalue="custom",
                           offvalue="custom",
                           command=lambda: set_preset("custom"))
    m_opts.add_separator()
    m_opts.add_command(label="Открыть папку установки",
                       command=lambda: open_install_dir())
    menubar.add_cascade(label="Параметры установки", menu=m_opts)

    m_tools = tk.Menu(menubar, tearoff=0)
    m_tools.add_command(label="Выбрать всё", command=lambda: set_all(True))
    m_tools.add_command(label="Снять все галочки",
                        command=lambda: set_all(False))
    menubar.add_cascade(label="Утилиты", menu=m_tools)

    m_svc = tk.Menu(menubar, tearoff=0)
    m_svc.add_command(label="Удалить установленные утилиты…",
                      command=lambda: start_uninstall())
    menubar.add_cascade(label="Сервис", menu=m_svc)

    root.config(menu=menubar)

    def set_preset(preset: str) -> None:
        state["preset"].set(preset)
        if preset == "local":
            state["install_dir"].set(str(default_install_dir()))
        elif preset == "program_files":
            state["install_dir"].set(str(program_files_dir()))
        else:  # custom
            path = filedialog.askdirectory(title="Папка установки",
                                           initialdir=state["install_dir"].get())
            if path:
                state["install_dir"].set(path)
            else:
                # вернули пресет к тому, что реально в поле
                state["preset"].set(
                    "local" if state["install_dir"].get().lower()
                    == str(default_install_dir()).lower() else "custom")

    def set_all(value: bool) -> None:
        for var in state["components"].values():
            var.set(value)

    def open_install_dir() -> None:
        p = Path(state["install_dir"].get())
        try:
            p.mkdir(parents=True, exist_ok=True)
            if IS_WINDOWS:
                os.startfile(str(p))
            else:
                subprocess.Popen(["xdg-open", str(p)])
        except Exception as e:
            messagebox.showerror("Ошибка", str(e))

    # ---------- шапка ----------
    header = tk.Frame(root, bg="#2563eb")
    header.pack(fill="x")
    tk.Label(header, text="📦  Установщик утилит",
             bg="#2563eb", fg="white",
             font=("Segoe UI", 15, "bold")).pack(
        side="left", padx=16, pady=14)
    tk.Label(header, text=f"{len(tools)} компонент(ов) найдено",
             bg="#2563eb", fg="#bfdbfe",
             font=("Segoe UI", 9)).pack(side="right", padx=16)

    # ---------- компоненты ----------
    comp_frame = tk.LabelFrame(root, text="  Что устанавливать  ",
                               bg="#f0f2f5", fg="#334155",
                               font=("Segoe UI", 10, "bold"),
                               padx=10, pady=8)
    comp_frame.pack(fill="x", padx=16, pady=(14, 6))

    if not tools:
        tk.Label(comp_frame, text="Утилиты не найдены рядом с установщиком.",
                 bg="#f0f2f5", fg="#dc2626",
                 font=("Segoe UI", 9)).pack(anchor="w")
    else:
        for i, t in enumerate(tools):
            row = tk.Frame(comp_frame, bg="#f0f2f5")
            row.pack(fill="x", pady=2, anchor="w")
            tk.Checkbutton(
                row, text=t["name"], variable=state["components"][t["name"]],
                bg="#f0f2f5", fg="#0f172a", activebackground="#f0f2f5",
                font=("Segoe UI", 10, "bold"), bd=0, highlightthickness=0,
                cursor="hand2",
            ).pack(side="left")
            if t["desc"]:
                tk.Label(row, text=t["desc"], bg="#f0f2f5", fg="#64748b",
                         font=("Segoe UI", 9)).pack(side="left", padx=10)

    # ---------- папка + опции ----------
    dir_frame = tk.LabelFrame(root, text="  Куда устанавливать  ",
                              bg="#f0f2f5", fg="#334155",
                              font=("Segoe UI", 10, "bold"),
                              padx=10, pady=8)
    dir_frame.pack(fill="x", padx=16, pady=6)

    entry_row = tk.Frame(dir_frame, bg="#f0f2f5")
    entry_row.pack(fill="x")
    tk.Entry(entry_row, textvariable=state["install_dir"],
             font=("Consolas", 10), relief="solid", bd=1).pack(
        side="left", fill="x", expand=True, ipady=3)
    tk.Button(entry_row, text="Обзор…", command=lambda: set_preset("custom"),
              relief="flat", bg="#e2e8f0", font=("Segoe UI", 9),
              padx=10, pady=3, cursor="hand2").pack(side="left", padx=(6, 0))

    opt_row = tk.Frame(dir_frame, bg="#f0f2f5")
    opt_row.pack(fill="x", pady=(8, 0))
    tk.Checkbutton(opt_row, text="Ярлык на рабочем столе",
                   variable=state["desktop"], bg="#f0f2f5", fg="#0f172a",
                   activebackground="#f0f2f5", font=("Segoe UI", 9),
                   bd=0, highlightthickness=0, cursor="hand2").pack(
        side="left")
    tk.Checkbutton(opt_row, text="Ярлык в меню Пуск",
                   variable=state["startmenu"], bg="#f0f2f5", fg="#0f172a",
                   activebackground="#f0f2f5", font=("Segoe UI", 9),
                   bd=0, highlightthickness=0, cursor="hand2").pack(
        side="left", padx=(18, 0))
    tk.Checkbutton(opt_row, text="Добавить в PATH",
                   variable=state["add_path"], bg="#f0f2f5", fg="#0f172a",
                   activebackground="#f0f2f5", font=("Segoe UI", 9),
                   bd=0, highlightthickness=0, cursor="hand2").pack(
        side="left", padx=(18, 0))

    # ---------- журнал ----------
    log_frame = tk.LabelFrame(root, text="  Журнал  ",
                              bg="#f0f2f5", fg="#334155",
                              font=("Segoe UI", 10, "bold"),
                              padx=10, pady=6)
    log_frame.pack(fill="both", expand=True, padx=16, pady=6)

    log_box = tk.Text(log_frame, height=7, wrap="word", state="disabled",
                      bg="#0f172a", fg="#e2e8f0", font=("Consolas", 9),
                      relief="flat", padx=8, pady=6)
    log_box.pack(fill="both", expand=True)

    # ---------- кнопки ----------
    btn_row = tk.Frame(root, bg="#f0f2f5")
    btn_row.pack(fill="x", padx=16, pady=(0, 14))

    install_btn = tk.Button(
        btn_row, text="⬇  Установить", command=None,
        bg="#16a34a", fg="white", relief="flat",
        font=("Segoe UI", 11, "bold"), padx=22, pady=7, cursor="hand2",
        activebackground="#15803d")
    install_btn.pack(side="right")
    tk.Button(btn_row, text="Выход", command=root.destroy,
              bg="#e2e8f0", fg="#334155", relief="flat",
              font=("Segoe UI", 10), padx=14, pady=7, cursor="hand2").pack(
        side="right", padx=(0, 8))

    # ---------- действия ----------
    busy = {"value": False}

    def run_in_thread(target, *args) -> None:
        if busy["value"]:
            return
        busy["value"] = True
        install_btn.config(state="disabled", text="⏳ Подождите…")
        threading.Thread(target=_wrapper, args=(target, *args),
                         daemon=True).start()

    def _wrapper(target, *args) -> None:
        try:
            target(*args)
        except Exception as e:  # noqa: BLE001
            log(f"❌ Ошибка: {e}")
        finally:
            q.put("__DONE__")

    def done_watcher() -> None:
        try:
            while True:
                item = q.get_nowait()
                if item == "__DONE__":
                    busy["value"] = False
                    install_btn.config(state="normal", text="⬇  Установить")
                    continue
                log_box.configure(state="normal")
                log_box.insert("end", item + "\n")
                log_box.see("end")
                log_box.configure(state="disabled")
        except queue.Empty:
            pass
        root.after(80, done_watcher)

    def start_install() -> None:
        selected = [t for t in tools if state["components"][t["name"]].get()]
        if not selected:
            messagebox.showwarning("Внимание",
                                   "Выберите хотя бы одну утилиту.")
            return
        install_dir = Path(state["install_dir"].get().strip() or
                           default_install_dir())
        if not install_dir.is_absolute():
            messagebox.showerror("Ошибка", "Укажите полный путь к папке.")
            return
        if install_dir.exists() and any(install_dir.iterdir()):
            if not messagebox.askyesno(
                    "Перезаписать?",
                    f"Папка {install_dir} не пуста.\n"
                    "Продолжить и обновить содержимое?"):
                return

        desktop = state["desktop"].get()
        startmenu = state["startmenu"].get()
        add_path = state["add_path"].get()
        names = ", ".join(t["name"] for t in selected)

        def job() -> None:
            log(f"▶ Установка: {names}")
            log(f"  Папка: {install_dir}")
            run_install(selected, install_dir, desktop, startmenu,
                        add_path, log)
            log("✅ Готово! Утилиты установлены.")
            if desktop or startmenu:
                log("   Ярлыки созданы согласно выбранным параметрам.")

        run_in_thread(job)

    def start_uninstall() -> None:
        if not messagebox.askyesno(
                "Удаление",
                "Удалить установленные утилиты и ярлыки?"):
            return

        def job() -> None:
            log("▶ Удаление…")
            failed = run_uninstall(log)
            if failed:
                log("⚠ Не удалось удалить: " + "; ".join(failed))
            else:
                log("✅ Удаление завершено.")

        run_in_thread(job)

    install_btn.config(command=start_install)

    root.after(80, done_watcher)
    log("Установщик готов. Отметьте компоненты и нажмите «Установить».")
    root.mainloop()


# ============================================================
#  CLI
# ============================================================

def main() -> None:
    if IS_WINDOWS:
        try:
            sys.stdout.reconfigure(encoding="utf-8")
            sys.stderr.reconfigure(encoding="utf-8")
        except Exception:
            pass

    args = sys.argv[1:]

    if "--uninstall" in args:
        def log(m: str) -> None:
            print(m, flush=True)
        failed = run_uninstall(log)
        print("✅ Удалено." if not failed else "⚠ " + "; ".join(failed))
        try:
            input("Press Enter to close...")
        except (EOFError, KeyboardInterrupt):
            pass
        return

    initial_dir = None
    if "--dir" in args:
        i = args.index("--dir")
        if i + 1 < len(args):
            initial_dir = args[i + 1]

    launch_gui(initial_dir)


if __name__ == "__main__":
    main()
