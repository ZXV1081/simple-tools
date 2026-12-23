#!/usr/bin/env python3
"""pyserver — Local HTTP server CLI + GUI."""

import os
import sys
import json
import time
import signal
import socket
import subprocess
import threading
import queue
import http.server
import socketserver
from datetime import datetime

__version__ = "1.1.0"


# ============================================================
#  STATE DIR
# ============================================================

def get_state_dir():
    return os.path.join(os.path.expanduser("~"), ".pyserver")

def get_logs_dir():
    d = os.path.join(get_state_dir(), "logs")
    os.makedirs(d, exist_ok=True)
    return d

def get_meta_dir():
    d = os.path.join(get_state_dir(), "meta")
    os.makedirs(d, exist_ok=True)
    return d


# ============================================================
#  PROCESS HELPERS
# ============================================================

def is_process_alive(pid):
    if pid is None:
        return False
    if os.name == "nt":
        try:
            import ctypes
            h = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))
            if h:
                ctypes.windll.kernel32.CloseHandle(h)
                return True
            return False
        except Exception:
            return False
    else:
        try:
            os.kill(int(pid), 0)
            return True
        except (OSError, ValueError):
            return False


def kill_process(pid, graceful=True):
    if pid is None:
        return False
    try:
        if os.name == "nt":
            if graceful:
                try:
                    os.kill(int(pid), signal.CTRL_BREAK_EVENT)
                    time.sleep(0.4)
                except Exception:
                    pass
            if is_process_alive(pid):
                subprocess.run(["taskkill", "/F", "/PID", str(pid)],
                               capture_output=True, check=False)
        else:
            if graceful:
                os.kill(int(pid), signal.SIGTERM)
                for _ in range(20):
                    if not is_process_alive(pid):
                        break
                    time.sleep(0.05)
            if is_process_alive(pid):
                os.kill(int(pid), signal.SIGKILL)
        return True
    except Exception:
        return False


# ============================================================
#  SERVER ID / META
# ============================================================

def allocate_server_id():
    meta_dir = get_meta_dir()
    existing = set()
    for f in os.listdir(meta_dir):
        if f.endswith(".json"):
            try:
                existing.add(int(f[:-5]))
            except ValueError:
                pass
    n = 1
    while n in existing:
        n += 1
    return n


def save_meta(server_id, data):
    path = os.path.join(get_meta_dir(), f"{server_id}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def load_meta(server_id):
    path = os.path.join(get_meta_dir(), f"{server_id}.json")
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def delete_meta(server_id):
    try:
        os.remove(os.path.join(get_meta_dir(), f"{server_id}.json"))
    except OSError:
        pass


def list_all_servers():
    meta_dir = get_meta_dir()
    result = []
    for f in os.listdir(meta_dir):
        if f.endswith(".json"):
            try:
                sid = int(f[:-5])
                meta = load_meta(sid)
                if meta:
                    meta["id"] = sid
                    result.append(meta)
            except ValueError:
                pass
    result.sort(key=lambda x: x["id"])
    return result


# ============================================================
#  LINK / IP
# ============================================================

def resolve_link(link):
    if not link or not os.path.exists(link):
        return None, None
    if os.path.isfile(link):
        return os.path.dirname(os.path.abspath(link)), os.path.basename(link)
    for c in ("index.html", "index.htm", "main.html"):
        if os.path.exists(os.path.join(link, c)):
            return os.path.abspath(link), c
    return os.path.abspath(link), None


def get_lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return None


# ============================================================
#  HTTP SERVER (shared by CLI and GUI)
# ============================================================

class ReusableTCPServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True
    block_on_close = False


def run_server(args, server_id, background=False):
    directory, start_file = resolve_link(args["link"])
    if not directory:
        msg = f"Path not found: {args['link']}"
        if background:
            try:
                with open(os.path.join(get_logs_dir(), f"{server_id}.log"),
                          "w", encoding="utf-8") as f:
                    f.write(f"ERROR: {msg}\n")
            except Exception:
                pass
        else:
            print(f"❌ {msg}", file=sys.stderr)
        return 1

    host = "127.0.0.1" if args["type"] in ("localhost", "l") else "0.0.0.0"
    port = args["port"]
    log_path = os.path.join(get_logs_dir(), f"{server_id}.log")
    log_file = open(log_path, "w", encoding="utf-8")

    def log(msg):
        line = f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
        try:
            log_file.write(line + "\n")
            log_file.flush()
        except Exception:
            pass
        if not background:
            print(line, flush=True)

    log("=" * 60)
    log(f"Server #{server_id} starting")
    log(f"Link:      {args['link']}")
    log(f"Directory: {directory}")
    log(f"Start:     {start_file or '(none)'}")
    log(f"Type:      {args['type']}  ->  host {host}")
    log(f"Port:      {port}")

    save_meta(server_id, {
        "id": server_id, "link": args["link"], "directory": directory,
        "start_file": start_file, "type": args["type"], "host": host,
        "port": port, "pid": os.getpid(),
        "started": datetime.now().isoformat(), "background": background,
    })

    directory_ref = directory
    start_ref = start_file

    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **kw):
            super().__init__(*a, directory=directory_ref, **kw)

        def do_GET(self):
            if start_ref and self.path in ("/", ""):
                self.path = "/" + start_ref
            return super().do_GET()

        def log_message(self, fmt, *a):
            log(f"[{self.address_string()}] {fmt % a}")

    try:
        httpd = ReusableTCPServer((host, port), Handler)
    except OSError as e:
        log(f"ERROR: cannot bind {host}:{port}: {e}")
        if not background:
            print(f"❌ Cannot bind {host}:{port}: {e}", file=sys.stderr)
        try:
            log_file.close()
        except Exception:
            pass
        delete_meta(server_id)
        return 1

    if host == "127.0.0.1":
        log(f"URL: http://127.0.0.1:{port}/")
    else:
        log(f"URL: http://127.0.0.1:{port}/")
        lan = get_lan_ip()
        if lan:
            log(f"URL: http://{lan}:{port}/")
    log("=" * 60)
    log("Server ready. Ctrl+C to stop.")

    def handle_sig(signum, frame):
        log(f"Received signal {signum}, shutting down...")
        threading.Thread(target=httpd.shutdown, daemon=True).start()

    try:
        signal.signal(signal.SIGINT, handle_sig)
        if os.name == "nt":
            try:
                signal.signal(signal.SIGBREAK, handle_sig)
            except Exception:
                pass
        else:
            signal.signal(signal.SIGTERM, handle_sig)
    except Exception:
        pass

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        log("Interrupted")
    finally:
        try:
            httpd.server_close()
        except Exception:
            pass
        log(f"Server #{server_id} stopped")
        log("=" * 60)
        try:
            log_file.close()
        except Exception:
            pass
    return 0


# ============================================================
#  LOGS COMMANDS
# ============================================================

def cmd_logs_list():
    servers = list_all_servers()
    if not servers:
        print("No servers found.")
        return
    print(f"{'ID':<4} {'STATUS':<10} {'PORT':<6} {'TYPE':<10} LINK")
    print("-" * 78)
    for s in servers:
        alive = is_process_alive(s.get("pid"))
        status = "running" if alive else "stopped"
        print(f"{s['id']:<4} {status:<10} {str(s.get('port', '?')):<6} "
              f"{str(s.get('type', '?')):<10} {s.get('link', '?')}")


def cmd_logs_tail(server_id):
    log_path = os.path.join(get_logs_dir(), f"{server_id}.log")
    if not os.path.exists(log_path):
        print(f"❌ No log for server #{server_id}", file=sys.stderr)
        sys.exit(1)
    with open(log_path, "r", encoding="utf-8") as f:
        content = f.read()
    if content:
        print(content, end="", flush=True)
    last_pos = os.path.getsize(log_path)
    meta = load_meta(server_id)
    if not meta or not is_process_alive(meta.get("pid")):
        print(f"\n[Server #{server_id} is not running. Log complete.]")
        return
    print(f"\n[Tailing server #{server_id}... Ctrl+C to stop]")
    try:
        while True:
            meta = load_meta(server_id)
            alive = bool(meta and is_process_alive(meta.get("pid")))
            try:
                with open(log_path, "r", encoding="utf-8") as f:
                    f.seek(last_pos)
                    new = f.read()
                    if new:
                        print(new, end="", flush=True)
                        last_pos = f.tell()
            except FileNotFoundError:
                print(f"\n[Log file for server #{server_id} was deleted.]")
                return
            if not alive:
                try:
                    with open(log_path, "r", encoding="utf-8") as f:
                        f.seek(last_pos)
                        rest = f.read()
                        if rest:
                            print(rest, end="", flush=True)
                except FileNotFoundError:
                    pass
                print(f"\n[Server #{server_id} stopped.]")
                return
            time.sleep(0.2)
    except KeyboardInterrupt:
        print("\n[Stopped tailing]")


def cmd_logs_del(server_id):
    meta = load_meta(server_id)
    if meta:
        pid = meta.get("pid")
        if is_process_alive(pid):
            print(f"Stopping server #{server_id} (pid {pid})...")
            kill_process(pid, graceful=True)
    delete_meta(server_id)
    try:
        os.remove(os.path.join(get_logs_dir(), f"{server_id}.log"))
        print(f"✅ Log for server #{server_id} deleted.")
    except FileNotFoundError:
        print(f"ℹ Log for server #{server_id} not found.")


def handle_logs(args_list):
    if not args_list:
        cmd_logs_list()
    elif args_list[0] == "del":
        if len(args_list) < 2:
            print("Usage: pyserver -logs del <id>", file=sys.stderr)
            return
        try:
            cmd_logs_del(int(args_list[1]))
        except ValueError:
            print(f"Invalid server id: {args_list[1]}", file=sys.stderr)
    else:
        try:
            cmd_logs_tail(int(args_list[0]))
        except ValueError:
            print(f"Invalid server id: {args_list[0]}", file=sys.stderr)


# ============================================================
#  GUI  (pyserver g / pyserver gui)
# ============================================================

def launch_gui():
    try:
        import tkinter as tk
        from tkinter import filedialog, messagebox
    except ImportError:
        print("❌ tkinter is not available. Install it first.", file=sys.stderr)
        sys.exit(1)

    class LogWindow(tk.Toplevel):
        def __init__(self, master):
            super().__init__(master)
            self.title("📋 Логи сервера")
            self.geometry("600x380")
            self.configure(bg="#1e1e1e")
            tb = tk.Frame(self, bg="#2d2d2d")
            tb.pack(fill="x")
            tk.Label(tb, text="📋 Логи сервера", bg="#2d2d2d", fg="white",
                     font=("Segoe UI", 9, "bold")).pack(side="left", padx=10, pady=6)
            tk.Button(tb, text="Очистить", command=self.clear, bg="#3d3d3d",
                      fg="white", relief="flat", font=("Segoe UI", 8),
                      padx=10, pady=2, cursor="hand2",
                      activebackground="#4d4d4d",
                      activeforeground="white").pack(side="right", padx=8, pady=5)
            self.text = tk.Text(self, wrap="word", bg="#1e1e1e", fg="#d4d4d4",
                                font=("Consolas", 9), relief="flat",
                                insertbackground="white", padx=10, pady=8)
            self.text.pack(fill="both", expand=True)
            self.text.tag_config("info", foreground="#4ec9b0")
            self.text.tag_config("error", foreground="#f48771")
            self.text.tag_config("url", foreground="#569cd6")
            self.text.tag_config("header", foreground="#dcdcaa",
                                 font=("Consolas", 9, "bold"))
            self.text.bind("<Key>", lambda e: "break")
            self.protocol("WM_DELETE_WINDOW", self.hide)
            self.withdraw()

        def append(self, msg, tag=None):
            if tag:
                self.text.insert("end", msg + "\n", tag)
            else:
                self.text.insert("end", msg + "\n")
            self.text.see("end")

        def clear(self):
            self.text.delete("1.0", "end")

        def hide(self):
            self.withdraw()

        def show(self):
            self.deiconify()
            self.lift()
            self.focus()

    class ServerApp:
        def __init__(self, root):
            self.root = root
            root.title("HTML / File Server")
            root.geometry("560x250")
            root.configure(bg="#f0f0f0")
            root.minsize(480, 230)
            self.httpd = None
            self.server_thread = None
            self.current_url = None
            self._stop_worker_done = False
            self.log_queue = queue.Queue()
            self.log_window = LogWindow(root)
            self.build_ui()
            self._poll_logs()

        def _poll_logs(self):
            try:
                while True:
                    item = self.log_queue.get_nowait()
                    if isinstance(item, tuple):
                        msg, tag = item
                    else:
                        msg, tag = item, None
                    self.log_window.append(msg, tag)
            except queue.Empty:
                pass
            try:
                self.root.after(80, self._poll_logs)
            except Exception:
                pass

        def build_ui(self):
            import tkinter as tk
            P = 12
            header = tk.Frame(self.root, bg="#f0f0f0")
            header.pack(fill="x", padx=P, pady=(10, 4))
            tk.Label(header, text="🌐 HTML / File Server", bg="#f0f0f0",
                     fg="#222", font=("Segoe UI", 12, "bold")).pack(side="left")
            self.status_label = tk.Label(header, text="Готов к работе",
                                         bg="#f0f0f0", fg="#888",
                                         font=("Segoe UI", 9))
            self.status_label.pack(side="left", padx=(10, 0))
            self.status_label.bind("<Button-1>", self.open_url)
            self.log_btn = tk.Button(header, text="📋 Логи",
                                     command=self.toggle_logs, bg="#4a5568",
                                     fg="white", relief="flat",
                                     font=("Segoe UI", 9, "bold"),
                                     padx=10, pady=3, cursor="hand2",
                                     activebackground="#2d3748",
                                     activeforeground="white")
            self.log_btn.pack(side="right")

            card1 = tk.Frame(self.root, bg="white")
            card1.pack(fill="x", padx=P, pady=(6, 0))
            tk.Label(card1, text="📂  Ресурс (папка или HTML-файл)",
                     bg="white", fg="#444",
                     font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=10, pady=(8, 4))
            row = tk.Frame(card1, bg="white")
            row.pack(fill="x", padx=10, pady=(0, 8))
            self.path_var = tk.StringVar()
            tk.Entry(row, textvariable=self.path_var, font=("Segoe UI", 9),
                     relief="solid", bd=1).pack(side="left", fill="x",
                                                expand=True, ipady=3)
            tk.Button(row, text="📁", command=self.pick_folder, width=3,
                      bg="#3b82f6", fg="white", relief="flat",
                      font=("Segoe UI", 9), cursor="hand2",
                      activebackground="#2563eb").pack(side="left", padx=(5, 0))
            tk.Button(row, text="🌐", command=self.pick_file, width=3,
                      bg="#10b981", fg="white", relief="flat",
                      font=("Segoe UI", 9), cursor="hand2",
                      activebackground="#059669").pack(side="left", padx=(3, 0))

            card2 = tk.Frame(self.root, bg="white")
            card2.pack(fill="x", padx=P, pady=(6, 0))
            srow = tk.Frame(card2, bg="white")
            srow.pack(fill="x", padx=10, pady=7)
            tk.Label(srow, text="⚙", bg="white", fg="#444",
                     font=("Segoe UI", 10)).pack(side="left")
            self.bind_var = tk.StringVar(value="localhost")
            tk.Radiobutton(srow, text="localhost", variable=self.bind_var,
                           value="localhost", bg="white", fg="#333",
                           font=("Segoe UI", 9), activebackground="white",
                           selectcolor="white", highlightthickness=0,
                           bd=0).pack(side="left", padx=(4, 0))
            tk.Radiobutton(srow, text="локальная сеть", variable=self.bind_var,
                           value="lan", bg="white", fg="#333",
                           font=("Segoe UI", 9), activebackground="white",
                           selectcolor="white", highlightthickness=0,
                           bd=0).pack(side="left", padx=(6, 0))
            tk.Label(srow, text="Порт:", bg="white", fg="#333",
                     font=("Segoe UI", 9)).pack(side="left", padx=(12, 0))
            self.port_var = tk.StringVar(value="8000")
            tk.Entry(srow, textvariable=self.port_var, width=6,
                     font=("Segoe UI", 9), relief="solid",
                     bd=1).pack(side="left", padx=(4, 0), ipady=2)

            btn_frame = tk.Frame(self.root, bg="#f0f0f0")
            btn_frame.pack(fill="x", padx=P, pady=(8, 10))
            self.start_btn = tk.Button(btn_frame, text="▶  Запустить",
                                       command=self.start_server, bg="#22c55e",
                                       fg="black", relief="flat",
                                       font=("Segoe UI", 10, "bold"),
                                       padx=14, pady=5, cursor="hand2",
                                       activebackground="#16a34a")
            self.start_btn.pack(side="left")
            self.stop_btn = tk.Button(btn_frame, text="■  Остановить",
                                      command=self.stop_server, bg="#ef4444",
                                      fg="black", relief="flat",
                                      font=("Segoe UI", 10, "bold"),
                                      padx=14, pady=5, cursor="hand2",
                                      state="disabled",
                                      activebackground="#dc2626")
            self.stop_btn.pack(side="left", padx=(8, 0))

        def toggle_logs(self):
            if self.log_window.state() == "withdrawn":
                self.log_window.show()
                self.log_btn.config(text="📋 Скрыть")
            else:
                self.log_window.hide()
                self.log_btn.config(text="📋 Логи")

        def open_url(self, event=None):
            if self.current_url:
                import webbrowser
                webbrowser.open(self.current_url)

        def pick_folder(self):
            from tkinter import filedialog
            p = filedialog.askdirectory()
            if p:
                self.path_var.set(p)

        def pick_file(self):
            from tkinter import filedialog
            p = filedialog.askopenfilename(
                filetypes=[("HTML", "*.html *.htm"), ("Все файлы", "*.*")])
            if p:
                self.path_var.set(p)

        def start_server(self):
            from tkinter import messagebox
            if self.httpd is not None:
                return
            directory, start_file = resolve_link(self.path_var.get().strip())
            if not directory:
                messagebox.showerror("Ошибка",
                                     "Укажите существующую папку или HTML-файл")
                return
            try:
                port = int(self.port_var.get())
                if not (1 <= port <= 65535):
                    raise ValueError
            except ValueError:
                messagebox.showerror("Ошибка", "Неверный номер порта")
                return
            host = "127.0.0.1" if self.bind_var.get() == "localhost" else "0.0.0.0"
            directory_ref = directory
            start_ref = start_file
            log_q = self.log_queue

            class Handler(http.server.SimpleHTTPRequestHandler):
                def __init__(self, *a, **kw):
                    super().__init__(*a, directory=directory_ref, **kw)

                def do_GET(self):
                    if start_ref and self.path in ("/", ""):
                        self.path = "/" + start_ref
                    return super().do_GET()

                def log_message(self, fmt, *a):
                    try:
                        log_q.put((f"[{self.address_string()}] {fmt % a}", None))
                    except Exception:
                        pass

            try:
                self.httpd = ReusableTCPServer((host, port), Handler)
            except OSError as e:
                messagebox.showerror("Ошибка",
                                     f"Не удалось запустить сервер:\n{e}")
                return
            self.server_thread = threading.Thread(
                target=self.httpd.serve_forever, daemon=True)
            self.server_thread.start()
            self.start_btn.config(state="disabled")
            self.stop_btn.config(state="normal")
            if host == "127.0.0.1":
                display_url = f"http://127.0.0.1:{port}/"
            else:
                lan_ip = get_lan_ip()
                display_url = (f"http://{lan_ip}:{port}/" if lan_ip
                               else f"http://127.0.0.1:{port}/")
            self.current_url = display_url
            self.status_label.config(text=f"✅ {display_url}", fg="#3b82f6",
                                     cursor="hand2")
            log_q.put(("=" * 55, "header"))
            log_q.put((f"🚀 Сервер запущен: {host}:{port}", "info"))
            log_q.put((f"📂 {directory}", None))
            if start_file:
                log_q.put((f"🌐 Стартовый файл: {start_file}", "info"))
            else:
                log_q.put(("ℹ Стартовый HTML не найден — будет листинг",
                           None))
            log_q.put((f"🔗 http://127.0.0.1:{port}/", "url"))
            if host != "127.0.0.1":
                lan_ip = get_lan_ip()
                if lan_ip:
                    log_q.put((f"🌐 http://{lan_ip}:{port}/", "url"))
                    log_q.put((f"⚠ Разрешите порт {port} в брандмауэре",
                               None))
            log_q.put(("=" * 55, "header"))

        def stop_server(self):
            if self.httpd is None:
                return
            httpd = self.httpd
            self.httpd = None
            self.start_btn.config(state="disabled")
            self.stop_btn.config(state="disabled")
            self.status_label.config(text="⏳ Останавливаю...", fg="#888",
                                     cursor="")
            self._stop_worker_done = False

            def worker():
                try:
                    httpd.shutdown()
                except Exception:
                    pass
                try:
                    httpd.server_close()
                except Exception:
                    pass
                self._stop_worker_done = True

            threading.Thread(target=worker, daemon=True).start()
            self.root.after(80, self._check_stop_done)

        def _check_stop_done(self):
            try:
                if self._stop_worker_done:
                    self.start_btn.config(state="normal")
                    self.stop_btn.config(state="disabled")
                    self.current_url = None
                    self.status_label.config(text="⏹ Остановлен",
                                             fg="#ef4444", cursor="")
                    self.log_queue.put(("■ Сервер остановлен.", "error"))
                else:
                    self.root.after(80, self._check_stop_done)
            except Exception:
                pass

    root = tk.Tk()
    ServerApp(root)
    root.mainloop()


# ============================================================
#  CLI PARSING
# ============================================================

def parse_args(argv):
    r = {"link": None, "type": "localhost", "port": 8000, "offline": False,
         "logs": None, "help": False, "version": False, "internal_id": None}
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("-h", "--h", "--help"):
            r["help"] = True
        elif a in ("-v", "--v", "--version"):
            r["version"] = True
        elif a in ("-l", "-link"):
            i += 1
            if i < len(argv):
                r["link"] = argv[i]
        elif a in ("-t", "-type"):
            i += 1
            if i < len(argv):
                r["type"] = argv[i].lower()
        elif a in ("-p", "-port"):
            i += 1
            if i < len(argv):
                try:
                    r["port"] = int(argv[i])
                except ValueError:
                    print(f"Invalid port: {argv[i]}", file=sys.stderr)
                    sys.exit(1)
        elif a in ("-o", "-offline"):
            i += 1
            if i < len(argv):
                r["offline"] = argv[i].lower() in ("true", "1", "yes", "y")
        elif a == "-logs":
            vals = []
            i += 1
            while i < len(argv) and not argv[i].startswith("-"):
                vals.append(argv[i])
                i += 1
            r["logs"] = vals
            continue
        elif a == "--_id":
            i += 1
            if i < len(argv):
                r["internal_id"] = int(argv[i])
        else:
            print(f"Unknown argument: {a}", file=sys.stderr)
        i += 1
    return r


def print_help():
    print(f"""pyserver v{__version__} — Local HTTP server CLI + GUI

USAGE:
  pyserver g | gui                Launch tkinter GUI
  pyserver -l <link> [options]    Start server in console
  pyserver -logs [id]             List / tail logs
  pyserver -logs del <id>         Stop server & delete log
  pyserver -h                     Help

OPTIONS (aliases):
  -l, -link <path>       Path to folder or HTML file
  -t, -type <type>       localhost|router or l|r (default: localhost)
  -p, -port <port>       Port (default: 8000)
  -o, -offline <bool>    Background mode true|false (default: false)
  -logs                  List all servers
  -logs <id>             Tail real-time log of server <id>
  -logs del <id>         Stop <id> and delete its log
  -h, --h, --help        Show this help
  -v, --v, --version     Show version

EXAMPLES:
  pyserver g
  pyserver gui
  pyserver -l "C:\\site" -p 8080
  pyserver -l "C:\\site" -t router -p 8080 -o true
  pyserver -logs
  pyserver -logs 1
  pyserver -logs del 1
""")


def print_version():
    print(f"pyserver {__version__}")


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

    # ---- GUI shortcut ----
    first = sys.argv[1].lower()
    if first in ("g", "gui"):
        launch_gui()
        return

    args = parse_args(sys.argv[1:])

    if args["help"]:
        print_help()
        return
    if args["version"]:
        print_version()
        return
    if args["logs"] is not None:
        handle_logs(args["logs"])
        return
    if args["internal_id"] is not None:
        sys.exit(run_server(args, args["internal_id"], background=True))

    if not args["link"]:
        print("❌ Error: -l / -link is required", file=sys.stderr)
        print("   Run `pyserver -h` for help.", file=sys.stderr)
        sys.exit(1)

    if args["offline"]:
        sid = allocate_server_id()
        cmd = [sys.executable, os.path.abspath(__file__),
               "-l", args["link"], "-t", args["type"],
               "-p", str(args["port"]), "--_id", str(sid)]
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        if os.name == "nt":
            creationflags = (subprocess.DETACHED_PROCESS |
                             subprocess.CREATE_NEW_PROCESS_GROUP)
            subprocess.Popen(cmd, env=env, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL,
                             creationflags=creationflags, close_fds=True)
        else:
            subprocess.Popen(cmd, env=env, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL,
                             start_new_session=True, close_fds=True)
        started = False
        for _ in range(30):
            time.sleep(0.1)
            meta = load_meta(sid)
            if meta and is_process_alive(meta.get("pid")):
                started = True
                break
            log_path = os.path.join(get_logs_dir(), f"{sid}.log")
            if os.path.exists(log_path):
                try:
                    with open(log_path, "r", encoding="utf-8") as f:
                        if "ERROR:" in f.read():
                            break
                except Exception:
                    pass
        if started:
            print(f"🚀 Server #{sid} started in background")
            print(f"   Link: {args['link']}")
            print(f"   Type: {args['type']}")
            print(f"   Port: {args['port']}")
            if args["type"] in ("router", "r"):
                lan = get_lan_ip()
                if lan:
                    print(f"   LAN:  http://{lan}:{args['port']}/")
            print(f"   Logs: pyserver -logs {sid}")
            print(f"   Stop: pyserver -logs del {sid}")
        else:
            print(f"❌ Server #{sid} failed to start", file=sys.stderr)
            log_path = os.path.join(get_logs_dir(), f"{sid}.log")
            if os.path.exists(log_path):
                with open(log_path, "r", encoding="utf-8") as f:
                    print("\n--- Log ---", file=sys.stderr)
                    print(f.read(), file=sys.stderr)
            else:
                print(f"   Check log: pyserver -logs {sid}", file=sys.stderr)
        print()
        try:
            input("Press Enter to close...")
        except (EOFError, KeyboardInterrupt):
            pass
    else:
        sid = allocate_server_id()
        try:
            rc = run_server(args, sid, background=False)
            sys.exit(rc)
        except KeyboardInterrupt:
            print("\nServer stopped.")


if __name__ == "__main__":
    main()