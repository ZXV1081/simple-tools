#!/usr/bin/env python3
"""pyhotkey — AutoHotkey-like program: GUI + CLI + shortcuts + text docs + hotkeys."""

import os
import sys
import json
import time
import signal
import platform
import subprocess
import threading
import webbrowser
from pathlib import Path
from datetime import datetime

__version__ = "1.0.0"

try:
    import keyboard as kb
    HAS_KEYBOARD = True
except ImportError:
    HAS_KEYBOARD = False

def is_process_alive(pid: int) -> bool:
    if pid is None:
        return False
    if platform.system() == "Windows":
        try:
            import ctypes
            h = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))
            if h:
                ctypes.windll.kernel32.CloseHandle(h)
                return True
            return False
        except Exception:
            return False
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError):
        return False


def daemon_log_path() -> Path:
    return state_dir() / "daemon.log"

# ============================================================
#  STATE
# ============================================================

def state_dir() -> Path:
    d = Path.home() / ".pyhotkey"
    d.mkdir(parents=True, exist_ok=True)
    return d

def config_path() -> Path:
    return state_dir() / "hotkeys.json"

def pid_file() -> Path:
    return state_dir() / "daemon.pid"

def load_config():
    p = config_path()
    if p.exists():
        try:
            with open(p, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {"hotkeys": [], "next_id": 1}

def save_config(cfg):
    with open(config_path(), "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)


# ============================================================
#  ACTIONS
# ============================================================

def execute_action(action: str, args: str):
    action = action.lower().strip()
    try:
        if action in ("run", "cmd", "exec"):
            subprocess.Popen(args, shell=True)
        elif action in ("open", "url"):
            webbrowser.open(args)
        elif action == "type":
            if HAS_KEYBOARD:
                kb.write(args)
        elif action == "say":
            say_tts(args)
        elif action == "notify":
            notify(args)
        elif action == "open_folder":
            open_folder(args)
        elif action == "sleep":
            time.sleep(float(args))
        else:
            print(f"Unknown action: {action}", file=sys.stderr)
    except Exception as e:
        print(f"Action error ({action}: {args}): {e}", file=sys.stderr)


def notify(msg: str):
    system = platform.system()
    try:
        if system == "Windows":
            safe = msg.replace("'", "''")
            subprocess.Popen([
                "powershell", "-WindowStyle", "Hidden", "-Command",
                "Add-Type -AssemblyName System.Windows.Forms; "
                "[System.Windows.Forms.MessageBox]::Show("
                f"'{safe}','PyHotkey')"
            ])
        elif system == "Darwin":
            subprocess.Popen([
                "osascript", "-e",
                f'display notification "{msg}" with title "PyHotkey"'
            ])
        else:
            subprocess.Popen(["notify-send", "PyHotkey", msg])
    except Exception:
        pass


def say_tts(text: str):
    system = platform.system()
    try:
        if system == "Windows":
            safe = text.replace("'", "''")
            subprocess.Popen([
                "powershell", "-WindowStyle", "Hidden", "-Command",
                "Add-Type -AssemblyName System.Speech; "
                "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                f"$s.Speak('{safe}')"
            ])
        elif system == "Darwin":
            subprocess.Popen(["say", text])
        else:
            subprocess.Popen(["espeak", text])
    except Exception:
        pass


def open_folder(path: str):
    system = platform.system()
    if system == "Windows":
        os.startfile(path)
    elif system == "Darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


# ============================================================
#  DESKTOP SHORTCUT / TEXT DOC
# ============================================================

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


def create_desktop_shortcut(name: str, target: str, args: str = "") -> str:
    desktop = desktop_dir()
    system = platform.system()

    if system == "Windows":
        lnk = desktop / f"{name}.lnk"
        ps = (
            "$ws = New-Object -ComObject WScript.Shell; "
            f"$s = $ws.CreateShortcut('{lnk}'); "
            f"$s.TargetPath = '{target}'; "
            f"$s.Arguments = '{args}'; "
            f"$s.WorkingDirectory = '{Path(target).parent}'; "
            "$s.Save()"
        )
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            capture_output=True, text=True
        )
        if r.returncode != 0:
            raise RuntimeError(r.stderr or "powershell failed")
        return str(lnk)

    if system == "Darwin":
        cmd = desktop / f"{name}.command"
        cmd.write_text(f'#!/bin/bash\n"{target}" {args}\n', encoding="utf-8")
        cmd.chmod(0o755)
        return str(cmd)

    # Linux
    f = desktop / f"{name.lower().replace(' ', '_')}.desktop"
    exec_line = f'"{target}"' + (f" {args}" if args else "")
    f.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name={name}\n"
        f"Exec={exec_line}\n"
        "Terminal=false\n",
        encoding="utf-8"
    )
    f.chmod(0o755)
    return str(f)


def create_text_document(name: str, content: str = "") -> str:
    desktop = desktop_dir()
    f = desktop / f"{name}.txt"
    f.write_text(content, encoding="utf-8")
    return str(f)


# ============================================================
#  HOTKEY MANAGER
# ============================================================

class HotkeyListener:
    def __init__(self):
        self.running = False

    def start(self, hotkeys_list):
        if not HAS_KEYBOARD:
            raise RuntimeError("pip install keyboard")
        self.stop()
        for hk in hotkeys_list:
            try:
                kb.add_hotkey(
                    hk["combo"],
                    lambda a=hk["action"], ar=hk["args"]: execute_action(a, ar),
                    suppress=False,
                )
            except Exception as e:
                print(f"Failed {hk['combo']}: {e}", file=sys.stderr)
        self.running = True

    def stop(self):
        if HAS_KEYBOARD:
            try:
                kb.unhook_all_hotkeys()
            except Exception:
                pass
        self.running = False


# ============================================================
#  CLI COMMANDS
# ============================================================

def cmd_list():
    cfg = load_config()
    if not cfg["hotkeys"]:
        print("No hotkeys configured.")
        return
    print(f"{'ID':<4} {'COMBO':<22} {'ACTION':<10} ARGS")
    print("-" * 72)
    for h in cfg["hotkeys"]:
        print(f"{h['id']:<4} {h['combo']:<22} {h['action']:<10} {h['args']}")


def cmd_add(combo, action, args):
    cfg = load_config()
    for h in cfg["hotkeys"]:
        if h["combo"] == combo:
            h["action"] = action
            h["args"] = args
            save_config(cfg)
            print(f"♻ Updated #{h['id']}: {combo} -> {action} {args}")
            return
    hid = cfg["next_id"]
    cfg["next_id"] += 1
    cfg["hotkeys"].append({
        "id": hid, "combo": combo, "action": action, "args": args,
    })
    save_config(cfg)
    print(f"✅ Added #{hid}: {combo} -> {action} {args}")


def cmd_remove(hid):
    cfg = load_config()
    before = len(cfg["hotkeys"])
    cfg["hotkeys"] = [h for h in cfg["hotkeys"] if h["id"] != hid]
    if len(cfg["hotkeys"]) == before:
        print(f"❌ Not found #{hid}")
        return
    save_config(cfg)
    print(f"✅ Removed #{hid}")


def cmd_run():
    def safe_print(msg):
        try:
            print(msg, flush=True)
        except Exception:
            pass

    cfg = load_config()
    if not cfg["hotkeys"]:
        safe_print("No hotkeys configured. Use `pyhotkey add ...`")
        return
    if not HAS_KEYBOARD:
        safe_print("❌ Install: pip install keyboard")
        sys.exit(1)

    safe_print(f"🚀 PyHotkey running ({len(cfg['hotkeys'])} hotkeys). "
               f"Ctrl+C to stop.")
    for h in cfg["hotkeys"]:
        safe_print(f"   {h['combo']:<22} -> {h['action']} {h['args']}")

    listener = HotkeyListener()
    try:
        listener.start(cfg["hotkeys"])
    except Exception as e:
        safe_print(f"❌ Failed to start listener: {e}")
        sys.exit(1)

    pid_file().write_text(str(os.getpid()))
    safe_print(f"✅ Listener active (PID {os.getpid()})")

    # Блокируемся без stdin — работает в DETACHED_PROCESS
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        safe_print("\n⏹ Stopped.")
    finally:
        listener.stop()
        try:
            pid_file().unlink()
        except Exception:
            pass

def cmd_status():
    pf = pid_file()
    if not pf.exists():
        print("⏹ Daemon not running (no PID file)")
        return
    try:
        pid = int(pf.read_text().strip())
    except Exception:
        print("⏹ Daemon not running (bad PID file)")
        pf.unlink(missing_ok=True)
        return
    if is_process_alive(pid):
        print(f"✅ Daemon running (PID {pid})")
        lf = daemon_log_path()
        if lf.exists():
            print(f"   Log:  {lf}")
            try:
                tail = lf.read_text(encoding="utf-8")[-1000:]
                print("   --- last lines ---")
                print(tail)
            except Exception:
                pass
    else:
        print(f"⏹ Daemon not running (stale PID {pid})")
        pf.unlink(missing_ok=True)

def _spawn_detached_daemon() -> bool:
    """Запустить фоновый daemon. Вернёт True, если он живой."""
    pf = pid_file()
    if pf.exists():
        try:
            old = int(pf.read_text().strip())
            if is_process_alive(old):
                return True   # уже работает
        except Exception:
            pass

    log_file = daemon_log_path()
    log_handle = open(log_file, "a", encoding="utf-8")
    log_handle.write(f"\n--- gui->daemon {datetime.now().isoformat()} ---\n")
    log_handle.flush()

    exe = sys.executable
    if platform.system() == "Windows":
        pw = Path(sys.executable).with_name("pythonw.exe")
        if pw.exists():
            exe = str(pw)

    cmd = [exe, os.path.abspath(__file__), "run"]
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"

    if platform.system() == "Windows":
        flags = (subprocess.DETACHED_PROCESS
                 | subprocess.CREATE_NEW_PROCESS_GROUP)
        proc = subprocess.Popen(
            cmd, env=env, creationflags=flags,
            stdin=subprocess.DEVNULL,
            stdout=log_handle, stderr=log_handle, close_fds=True,
        )
    else:
        proc = subprocess.Popen(
            cmd, env=env, stdin=subprocess.DEVNULL,
            stdout=log_handle, stderr=log_handle,
            start_new_session=True, close_fds=True,
        )
    log_handle.close()
    pf.write_text(str(proc.pid))

    time.sleep(0.8)
    return is_process_alive(proc.pid)


def _kill_daemon_silent():
    """Тихо остановить daemon (без print/диалогов)."""
    pf = pid_file()
    if not pf.exists():
        return
    try:
        pid = int(pf.read_text().strip())
        if is_process_alive(pid):
            if platform.system() == "Windows":
                subprocess.run(["taskkill", "/F", "/PID", str(pid)],
                               capture_output=True, check=False)
            else:
                os.kill(pid, signal.SIGTERM)
        pf.unlink(missing_ok=True)
    except Exception:
        pass

def cmd_daemon():
    pf = pid_file()
    if pf.exists():
        try:
            old = int(pf.read_text().strip())
            if is_process_alive(old):
                print(f"ℹ Daemon already running (PID {old})")
                print(f"   Log:  {daemon_log_path()}")
                print(f"   Stop: pyhotkey stop-daemon")
                return
        except Exception:
            pass

    log_file = daemon_log_path()
    log_handle = open(log_file, "a", encoding="utf-8")
    log_handle.write(f"\n--- daemon start {datetime.now().isoformat()} ---\n")
    log_handle.flush()

    # На Windows лучше pythonw.exe (без консоли)
    exe = sys.executable
    if platform.system() == "Windows":
        pw = Path(sys.executable).with_name("pythonw.exe")
        if pw.exists():
            exe = str(pw)

    cmd = [exe, os.path.abspath(__file__), "run"]

    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"

    if platform.system() == "Windows":
        flags = (subprocess.DETACHED_PROCESS
                 | subprocess.CREATE_NEW_PROCESS_GROUP)
        proc = subprocess.Popen(
            cmd,
            env=env,
            creationflags=flags,
            stdin=subprocess.DEVNULL,
            stdout=log_handle,
            stderr=log_handle,
            close_fds=True,
        )
    else:
        proc = subprocess.Popen(
            cmd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log_handle,
            stderr=log_handle,
            start_new_session=True,
            close_fds=True,
        )
    log_handle.close()
    pf.write_text(str(proc.pid))

    # Ждём и проверяем, что процесс выжил
    time.sleep(1.0)
    if not is_process_alive(proc.pid):
        print("❌ Daemon crashed immediately. Log:")
        try:
            tail = log_file.read_text(encoding="utf-8")[-2000:]
            print(tail)
        except Exception:
            pass
        pf.unlink(missing_ok=True)
        return

    print(f"🚀 Daemon started (PID {proc.pid})")
    print(f"   Log:  {log_file}")
    print(f"   Stop: pyhotkey stop-daemon")


def cmd_stop_daemon():
    pf = pid_file()
    if not pf.exists():
        print("No daemon PID file.")
        return
    try:
        pid = int(pf.read_text().strip())
    except ValueError:
        pf.unlink(missing_ok=True)
        print("Bad PID file, removed.")
        return
    try:
        if platform.system() == "Windows":
            subprocess.run(["taskkill", "/F", "/PID", str(pid)],
                           capture_output=True, check=False)
        else:
            os.kill(pid, signal.SIGTERM)
        pf.unlink(missing_ok=True)
        print(f"⏹ Daemon stopped (PID {pid})")
    except Exception as e:
        print(f"Error: {e}")


# ============================================================
#  GUI
# ============================================================

def launch_gui():
    try:
        import tkinter as tk
        from tkinter import ttk, filedialog, messagebox, simpledialog
    except ImportError:
        print("tkinter not available", file=sys.stderr)
        sys.exit(1)

    class HotkeyDialog(tk.Toplevel):
        def __init__(self, parent, initial=None):
            super().__init__(parent)
            self.title("Hotkey")
            self.geometry("440x280")
            self.result = None
            self.transient(parent)
            self.grab_set()

            tk.Label(self, text="Комбинация (ctrl+alt+a):").pack(
                anchor="w", padx=12, pady=(12, 2))
            self.combo_var = tk.StringVar(
                value=initial["combo"] if initial else "ctrl+alt+")
            tk.Entry(self, textvariable=self.combo_var,
                     font=("Consolas", 10)).pack(
                fill="x", padx=12, pady=(0, 8), ipady=4)

            tk.Label(self, text="Действие:").pack(anchor="w", padx=12)
            self.action_var = tk.StringVar(
                value=initial["action"] if initial else "run")
            ttk.Combobox(self, textvariable=self.action_var,
                         values=["run", "open", "type", "say", "notify", "cmd"],
                         state="readonly").pack(
                fill="x", padx=12, pady=(0, 8))

            tk.Label(self, text="Аргументы:").pack(anchor="w", padx=12)
            self.args_var = tk.StringVar(
                value=initial["args"] if initial else "")
            tk.Entry(self, textvariable=self.args_var,
                     font=("Consolas", 10)).pack(
                fill="x", padx=12, pady=(0, 4), ipady=4)

            tk.Label(self,
                     text="run notepad.exe | open https://ya.ru | type Hello | "
                          "say Привет | notify Msg | cmd calc",
                     fg="#888", font=("Segoe UI", 8)).pack(anchor="w", padx=12)

            br = tk.Frame(self)
            br.pack(fill="x", padx=12, pady=12)
            tk.Button(br, text="OK", command=self.ok, bg="#22c55e", fg="white",
                      relief="flat", padx=20, pady=5,
                      cursor="hand2").pack(side="right")
            tk.Button(br, text="Отмена", command=self.destroy, bg="#999",
                      fg="white", relief="flat", padx=15, pady=5,
                      cursor="hand2").pack(side="right", padx=(0, 5))

            self.bind("<Return>", lambda e: self.ok())
            self.bind("<Escape>", lambda e: self.destroy())
            self.wait_window(self)

        def ok(self):
            combo = self.combo_var.get().strip()
            action = self.action_var.get().strip()
            args = self.args_var.get().strip()
            if not combo or not action:
                messagebox.showerror("Ошибка", "Заполните поля")
                return
            self.result = (combo, action, args)
            self.destroy()

    class App:
        def __init__(self, root):
            self.root = root
            root.title(f"PyHotkey v{__version__}")
            root.geometry("700x480")
            root.configure(bg="#f0f0f0")
            self.listener = HotkeyListener()
            self.running = False
            self.build_menu()
            self.build_ui()
            self.refresh_list()
            self._update_status()

        def _update_status(self):
            if self.running:
                self.status_lbl.config(text="✅ Работает (GUI)", fg="#22c55e")
                return
            pf = pid_file()
            if pf.exists():
                try:
                    pid = int(pf.read_text().strip())
                    if is_process_alive(pid):
                        self.status_lbl.config(
                            text=f"✅ В фоне (PID {pid})", fg="#22c55e")
                        return
                except Exception:
                    pass
            self.status_lbl.config(text="⏹ Остановлен", fg="#888")


        def on_close(self):
            """Закрытие окна: hotkeys остаются работать в фоне."""
            if self.running:
                try:
                    # 1. Стоп локальный listener (иначе будут двойные срабатывания)
                    self.listener.stop()
                    self.running = False
                    # 2. Запуск daemon в фоне
                    if not _spawn_detached_daemon():
                        messagebox.showwarning(
                            "Внимание",
                            "Не удалось запустить фоновый процесс.\n"
                            "Hotkeys остановлены.\n\n"
                            "Проверьте ~/.pyhotkey/daemon.log")
                except Exception as e:
                    messagebox.showerror("Ошибка", str(e))
            self.root.destroy()


        def stop_daemon(self):
            """Явно остановить фоновый daemon из меню."""
            _kill_daemon_silent()
            self._update_status()
            messagebox.showinfo("Готово", "Фоновый daemon остановлен.")

        def build_menu(self):
            menubar = tk.Menu(self.root)

            m = tk.Menu(menubar, tearoff=0)
            m.add_command(label="📝  Создать текстовый документ",
                          command=self.create_text_doc)
            m.add_command(label="🔗  Создать ярлык на рабочем столе",
                          command=self.create_shortcut)
            m.add_command(label="⌨  Создать hotkey",
                          command=self.add_hotkey)
            m.add_separator()
            m.add_command(label="📁  Открыть папку данных",
                          command=self.open_data_dir)
            m.add_separator()
            m.add_command(label="🚪  Выход", command=self.root.quit)
            menubar.add_cascade(label="Меню", menu=m)

            hk = tk.Menu(menubar, tearoff=0)
            hk.add_command(label="➕  Добавить", command=self.add_hotkey)
            hk.add_command(label="✏  Редактировать", command=self.edit_hotkey)
            hk.add_command(label="🗑  Удалить", command=self.delete_hotkey)
            hk.add_separator()
            hk.add_command(label="▶  Запустить", command=self.start_listener)
            hk.add_command(label="■  Остановить", command=self.stop_listener)
            hk.add_command(label="■  Остановить daemon", command=self.stop_daemon)
            menubar.add_cascade(label="Hotkeys", menu=hk)

            h = tk.Menu(menubar, tearoff=0)
            h.add_command(label="О программе", command=self.about)
            menubar.add_cascade(label="Помощь", menu=h)

            self.root.config(menu=menubar)

        def build_ui(self):
            header = tk.Frame(self.root, bg="#f0f0f0")
            header.pack(fill="x", padx=12, pady=(10, 5))
            tk.Label(header, text="⌨  PyHotkey", bg="#f0f0f0",
                     font=("Segoe UI", 14, "bold")).pack(side="left")
            self.status_lbl = tk.Label(header, text="⏹ Остановлен",
                                       bg="#f0f0f0", fg="#888",
                                       font=("Segoe UI", 9))
            self.status_lbl.pack(side="left", padx=(12, 0))

            tb = tk.Frame(self.root, bg="#f0f0f0")
            tb.pack(fill="x", padx=12, pady=(5, 5))
            tk.Button(tb, text="➕ Добавить", command=self.add_hotkey,
                      bg="#3b82f6", fg="white", relief="flat",
                      font=("Segoe UI", 9), padx=10, pady=4,
                      cursor="hand2").pack(side="left")
            tk.Button(tb, text="✏ Изменить", command=self.edit_hotkey,
                      bg="#f59e0b", fg="white", relief="flat",
                      font=("Segoe UI", 9), padx=10, pady=4,
                      cursor="hand2").pack(side="left", padx=(5, 0))
            tk.Button(tb, text="🗑 Удалить", command=self.delete_hotkey,
                      bg="#ef4444", fg="white", relief="flat",
                      font=("Segoe UI", 9), padx=10, pady=4,
                      cursor="hand2").pack(side="left", padx=(5, 0))
            tk.Button(tb, text="■ Стоп", command=self.stop_listener,
                      bg="#666", fg="white", relief="flat",
                      font=("Segoe UI", 9), padx=10, pady=4,
                      cursor="hand2").pack(side="right")
            tk.Button(tb, text="▶ Запустить", command=self.start_listener,
                      bg="#22c55e", fg="white", relief="flat",
                      font=("Segoe UI", 9, "bold"), padx=10, pady=4,
                      cursor="hand2").pack(side="right", padx=(0, 5))

            frame = tk.Frame(self.root, bg="white")
            frame.pack(fill="both", expand=True, padx=12, pady=(5, 12))

            style = ttk.Style()
            try:
                style.theme_use('clam')
            except Exception:
                pass
            style.configure("Treeview", font=("Segoe UI", 9), rowheight=24)

            self.tree = ttk.Treeview(frame,
                                     columns=("id", "combo", "action", "args"),
                                     show="headings", selectmode="browse")
            self.tree.heading("id", text="ID")
            self.tree.heading("combo", text="Комбинация")
            self.tree.heading("action", text="Действие")
            self.tree.heading("args", text="Аргументы")
            self.tree.column("id", width=40, anchor="center", stretch=False)
            self.tree.column("combo", width=180)
            self.tree.column("action", width=100)
            self.tree.column("args", width=300)
            self.tree.pack(side="left", fill="both", expand=True)
            sc = ttk.Scrollbar(frame, orient="vertical",
                               command=self.tree.yview)
            self.tree.configure(yscrollcommand=sc.set)
            sc.pack(side="right", fill="y")
            self.tree.bind("<Double-1>", lambda e: self.edit_hotkey())

        def refresh_list(self):
            for it in self.tree.get_children():
                self.tree.delete(it)
            for h in load_config()["hotkeys"]:
                self.tree.insert("", "end",
                                 values=(h["id"], h["combo"],
                                         h["action"], h["args"]))

        def add_hotkey(self):
            dlg = HotkeyDialog(self.root)
            if dlg.result:
                cmd_add(*dlg.result)
                self.refresh_list()

        def edit_hotkey(self):
            sel = self.tree.selection()
            if not sel:
                messagebox.showinfo("Info", "Выберите hotkey")
                return
            vals = self.tree.item(sel[0], "values")
            hid = int(vals[0])
            cfg = load_config()
            hk = next((h for h in cfg["hotkeys"] if h["id"] == hid), None)
            if not hk:
                return
            dlg = HotkeyDialog(self.root, initial=hk)
            if dlg.result:
                cfg = load_config()
                for h in cfg["hotkeys"]:
                    if h["id"] == hid:
                        h["combo"], h["action"], h["args"] = dlg.result
                        break
                save_config(cfg)
                self.refresh_list()
                if self.running:
                    self.restart_listener()

        def delete_hotkey(self):
            sel = self.tree.selection()
            if not sel:
                return
            vals = self.tree.item(sel[0], "values")
            hid = int(vals[0])
            if messagebox.askyesno("Удалить", f"Удалить hotkey #{hid}?"):
                cmd_remove(hid)
                self.refresh_list()
                if self.running:
                    self.restart_listener()

        def start_listener(self):
            if self.running:
                return
            if not HAS_KEYBOARD:
                messagebox.showerror(
                    "Ошибка",
                    "Библиотека keyboard не установлена.\n\n"
                    "pip install keyboard")
                return
            cfg = load_config()
            if not cfg["hotkeys"]:
                messagebox.showinfo("Info", "Сначала добавьте hotkey")
                return
            _kill_daemon_silent()   # важно: убираем daemon, чтобы не дублировать
            try:
                self.listener.start(cfg["hotkeys"])
                self.running = True
                self._update_status()
            except Exception as e:
                messagebox.showerror("Ошибка", f"Не удалось запустить: {e}")

        def stop_listener(self):
            self.listener.stop()
            self.running = False
            _kill_daemon_silent()
            self._update_status()

        def restart_listener(self):
            if self.running:
                self.stop_listener()
                self.start_listener()

        def create_text_doc(self):
            name = simpledialog.askstring("Текстовый документ",
                                          "Имя файла (без .txt):")
            if not name:
                return
            content = simpledialog.askstring("Содержимое",
                                             "Текст документа:",
                                             initialvalue="")
            if content is None:
                content = ""
            try:
                path = create_text_document(name, content)
                messagebox.showinfo("Готово", f"Создано:\n{path}")
            except Exception as e:
                messagebox.showerror("Ошибка", str(e))

        def create_shortcut(self):
            name = simpledialog.askstring("Ярлык", "Название ярлыка:")
            if not name:
                return
            target = filedialog.askopenfilename(
                title="Выберите программу или файл")
            if not target:
                return
            args = simpledialog.askstring("Аргументы",
                                          "Аргументы (необязательно):",
                                          initialvalue="")
            try:
                path = create_desktop_shortcut(name, target, args or "")
                messagebox.showinfo("Готово", f"Ярлык создан:\n{path}")
            except Exception as e:
                messagebox.showerror("Ошибка", str(e))

        def open_data_dir(self):
            open_folder(str(state_dir()))

        def about(self):
            messagebox.showinfo(
                "О программе",
                f"PyHotkey v{__version__}\n\n"
                "Аналог AutoHotkey на Python.\n\n"
                "Действия:\n"
                "  run    — запустить программу\n"
                "  open   — открыть URL\n"
                "  type   — напечатать текст\n"
                "  say    — озвучить текст\n"
                "  notify — уведомление\n"
                "  cmd    — shell-команда")

    root = tk.Tk()
    app = App(root)
    root.protocol("WM_DELETE_WINDOW", app.on_close)
    root.mainloop()


# ============================================================
#  HELP
# ============================================================

def print_help():
    print(f"""PyHotkey v{__version__} — AutoHotkey-like (GUI + CLI)

USAGE:
  pyhotkey g | gui                       Запустить GUI
  pyhotkey run                           Запустить listener в консоли
  pyhotkey daemon                        Запустить listener в фоне
  pyhotkey stop-daemon                   Остановить фоновый listener
  pyhotkey status                        Проверить, жив ли daemon
  pyhotkey list                          Показать все hotkeys
  pyhotkey add <combo> <action> <args>   Добавить/обновить hotkey
  pyhotkey remove <id>                   Удалить hotkey
  pyhotkey -h | --help                   Эта справка
  pyhotkey -v | --version                Версия

ACTIONS:
  run      <program>     Запустить программу
  open     <url>         Открыть URL в браузере
  type     <text>        Напечатать текст
  say      <text>        Озвучить текст
  notify   <text>        Показать уведомление
  cmd      <command>     Shell-команда
  sleep    <seconds>     Пауза
  open_folder <path>     Открыть папку

ФОРМАТ КОМБИНАЦИЙ:
  ctrl+alt+a             Ctrl + Alt + A
  ctrl+shift+1           Ctrl + Shift + 1
  f1                     F1
  ctrl+alt+win+left      Стрелка влево

ПРИМЕРЫ:
  pyhotkey g
  pyhotkey add "ctrl+alt+n" run "notepad.exe"
  pyhotkey add "ctrl+alt+g" open "https://google.com"
  pyhotkey add "ctrl+alt+s" say "Привет мир"
  pyhotkey add "ctrl+alt+c" cmd "calc"
  pyhotkey add "ctrl+alt+t" type "Hello world"
  pyhotkey list
  pyhotkey run
  pyhotkey daemon
  pyhotkey stop-daemon
  pyhotkey remove 1

ЗАВИСИМОСТИ:
  pip install keyboard
""")


def print_version():
    print(f"pyhotkey {__version__}")


# ============================================================
#  MAIN
# ============================================================

def main():
    if os.name == "nt":
        try:
            sys.stdout.reconfigure(encoding="utf-8")
            sys.stderr.reconfigure(encoding="utf-8")
        except Exception:
            pass

    if len(sys.argv) <= 1:
        print_help()
        sys.exit(1)

    first = sys.argv[1].lower()

    if first == "status":
        cmd_status(); return
    if first in ("g", "gui"):
        launch_gui(); return
    if first in ("-h", "--h", "--help", "help"):
        print_help(); return
    if first in ("-v", "--v", "--version", "version"):
        print_version(); return
    if first == "list":
        cmd_list(); return
    if first == "run":
        cmd_run(); return
    if first == "daemon":
        cmd_daemon(); return
    if first in ("stop-daemon", "stopdaemon"):
        cmd_stop_daemon(); return
    if first == "add":
        if len(sys.argv) < 4:
            print("Usage: pyhotkey add <combo> <action> <args>",
                  file=sys.stderr)
            sys.exit(1)
        combo = sys.argv[2]
        action = sys.argv[3]
        args = " ".join(sys.argv[4:]) if len(sys.argv) > 4 else ""
        cmd_add(combo, action, args); return
    if first == "remove":
        if len(sys.argv) < 3:
            print("Usage: pyhotkey remove <id>", file=sys.stderr)
            sys.exit(1)
        try:
            cmd_remove(int(sys.argv[2]))
        except ValueError:
            print(f"Invalid id: {sys.argv[2]}", file=sys.stderr)
        return

    print(f"Unknown command: {first}", file=sys.stderr)
    print("Run `pyhotkey -h` for help.", file=sys.stderr)
    sys.exit(1)


if __name__ == "__main__":
    main()