"""Windowed host and device launcher for Windows and Linux."""

import json
import os
import platform
import queue
import re
import shlex
import shutil
import sqlite3
import ssl
import subprocess
import sys
import threading
import tkinter as tk
import webbrowser
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
from tkinter import filedialog, font, messagebox, ttk
from uuid import UUID

import httpx

from homemon.agent import pairing
from homemon.agent.collectors import LinuxCollector
from homemon.agent.desktop_host import lan_addresses
from homemon.agent.firewall import allow_local_devices
from homemon.agent.native_host import NativeHost
from homemon.agent.runner import run
from homemon.agent.windows import WindowsCollector
from homemon.agent.windows_sensor_logs import sensor_log_setting
from homemon.agent.workloads import WorkloadSettings


def data_dir() -> Path:
    if platform.system() == "Windows":
        return sensor_log_setting().parent
    return (
        Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
        / "homemon"
    )


def parse_code(text: str) -> tuple[str, str]:
    try:
        fields = shlex.split(text)
    except ValueError as exc:
        raise ValueError("Copy the connection code from Find devices.") from exc
    if fields[:1] == ["./join"]:
        fields = fields[1:]
    if len(fields) != 2 or not re.fullmatch(r"[a-fA-F0-9]{64}", fields[1]):
        raise ValueError("Copy the connection code from Find devices.")
    return fields[0], fields[1]


def create_shortcut() -> None:
    if not getattr(sys, "frozen", False):
        raise ValueError("Open the downloaded HomeMon app to create a shortcut.")
    target = str(Path(sys.executable).resolve())
    if platform.system() == "Windows":
        script = (
            "$shell=New-Object -ComObject WScript.Shell;"
            "$path=Join-Path ([Environment]::GetFolderPath('DesktopDirectory')) 'HomeMon.lnk';"
            "$link=$shell.CreateShortcut($path);"
            "$link.TargetPath=$env:HOMEMON_SHORTCUT_TARGET;$link.Save()"
        )
        subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            env={**os.environ, "HOMEMON_SHORTCUT_TARGET": target},
            check=True,
            timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return
    if "\n" in target or "\r" in target:
        raise ValueError("Move the app to a folder with a standard name first.")
    # Escape both the Exec argument and the desktop entry's string layer.
    escaped = target.replace("%", "%%")
    escaped = re.sub(r'["`$\\]', lambda match: "\\" + match[0], escaped).replace(
        "\\", "\\\\"
    )
    content = (
        "[Desktop Entry]\nType=Application\nName=HomeMon\n"
        f'Exec="{escaped}"\nIcon=utilities-system-monitor\nTerminal=false\n'
    )
    directory = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    apps = directory / "applications"
    apps.mkdir(parents=True, exist_ok=True)
    launcher = apps / "homemon-agent.desktop"
    launcher.write_text(content, encoding="utf-8")
    default_desktop = Path.home() / "Desktop"
    try:
        configured = subprocess.check_output(
            ["xdg-user-dir", "DESKTOP"], text=True, timeout=3
        ).strip()
        desktop = Path(configured) if configured else default_desktop
    except (OSError, subprocess.SubprocessError):
        desktop = default_desktop
    if desktop.is_dir() and desktop != Path.home():
        shortcut = desktop / launcher.name
        shortcut.write_text(content, encoding="utf-8")
        shortcut.chmod(0o755)


def main() -> None:
    directory = data_dir()
    identity = directory / "joined.json"
    workload_path = directory / "workloads.json"
    ca = directory / "pair-ca.pem"
    frozen_root = getattr(sys, "_MEIPASS", None)
    source_root = (
        Path(frozen_root) / "host-stack"
        if frozen_root
        else Path(__file__).resolve().parents[3]
    )
    migrations = source_root / "migrations"
    host = NativeHost(directory / "native-host", migrations)
    root = tk.Tk()
    root.title("HomeMon")
    root.geometry("640x470")
    root.minsize(600, 450)

    background, ink, muted, card = "#f3f3ec", "#202822", "#505c53", "#ffffff"
    accent, hover, border = "#245441", "#1a4131", "#bdc9bd"
    root.configure(background=background)
    family = "Segoe UI" if platform.system() == "Windows" else "Sans"
    font.nametofont("TkDefaultFont").configure(family=family, size=11)
    font.nametofont("TkTextFont").configure(size=11)
    title_font = font.nametofont("TkDefaultFont").copy()
    title_font.configure(size=23, weight="bold")
    brand_font = title_font.copy()
    brand_font.configure(size=13)
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure("TFrame", background=background)
    style.configure("TLabel", background=background, foreground=ink)
    style.configure("Muted.TLabel", foreground=muted)
    style.configure("Title.TLabel", font=title_font)
    style.configure("Card.TFrame", background=card)
    style.configure("Card.TLabel", background=card, foreground=muted)
    style.configure(
        "TButton", background=card, foreground=ink, bordercolor=border, padding=(14, 9)
    )
    style.map("TButton", background=[("active", "#e2ebe3")])
    style.configure(
        "Primary.TButton", background=accent, foreground="#ffffff", bordercolor=accent
    )
    style.map(
        "Primary.TButton",
        background=[("disabled", "#d8ded8"), ("active", hover)],
        foreground=[("disabled", muted)],
    )
    style.configure("TEntry", padding=9, fieldbackground=card, bordercolor=border)
    style.configure("TCombobox", padding=8, fieldbackground=card, bordercolor=border)

    root.columnconfigure((0, 2), weight=1)
    root.rowconfigure((0, 2), weight=1)
    root.columnconfigure(1, minsize=600)
    root.rowconfigure(1, minsize=410)
    shell = ttk.Frame(root, padding=(24, 16))
    shell.grid(row=1, column=1, sticky="nsew")
    header = ttk.Frame(shell)
    header.pack(fill="x")
    ttk.Label(header, text="HomeMon", font=brand_font).pack(side="left")
    ttk.Button(header, text="Create shortcut", command=lambda: shortcut()).pack(
        side="right"
    )
    body = ttk.Frame(shell)
    body.pack(fill="both", expand=True, pady=(22, 0))
    status = tk.StringVar()
    ttk.Label(shell, textvariable=status, style="Muted.TLabel", wraplength=485).pack(
        fill="x", pady=(12, 0)
    )
    events: queue.SimpleQueue[tuple[str, object]] = queue.SimpleQueue()
    stop = threading.Event()
    worker: threading.Thread | None = None
    controls: list[ttk.Widget] = []
    dashboard = ""
    host_running = False
    host_actions: ttk.Frame | None = None
    firewall_section: ttk.Frame | None = None
    firewall_button: ttk.Button | None = None
    firewall_status = tk.StringVar()
    current = ""
    close_after_work = False

    def workload_settings() -> WorkloadSettings:
        try:
            return WorkloadSettings(
                **json.loads(workload_path.read_text(encoding="utf-8"))
            )
        except (OSError, TypeError, ValueError):
            try:
                return WorkloadSettings.from_environment(desktop=True)
            except ValueError:
                return WorkloadSettings(docker="auto")

    def shortcut() -> None:
        try:
            create_shortcut()
            status.set("Shortcut created.")
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            status.set(str(exc))

    def notify(message: str) -> None:
        events.put(("status", message))

    def set_busy(busy: bool) -> None:
        for control in controls:
            control.state(["disabled"] if busy else ["!disabled"])

    def start_job(job: Callable[[], None]) -> None:
        nonlocal worker
        if worker is not None and worker.is_alive():
            return
        stop.clear()
        set_busy(True)

        def task() -> None:
            try:
                job()
            except httpx.HTTPStatusError as exc:
                notify(f"The server returned HTTP {exc.response.status_code}.")
            except httpx.RequestError:
                notify("Cannot reach the server. Check your network and try again.")
            except (OSError, ValueError, KeyError, sqlite3.Error) as exc:
                notify(str(exc))
            finally:
                events.put(("finished", None))

        worker = threading.Thread(target=task, daemon=True)
        worker.start()

    def panel(page: str, title: str, description: str) -> None:
        nonlocal current, host_actions, firewall_section, firewall_button
        current = page
        host_actions = None
        firewall_section = None
        firewall_button = None
        controls.clear()
        for child in body.winfo_children():
            child.destroy()
        status.set("")
        ttk.Label(body, text=title, style="Title.TLabel").pack(anchor="w")
        ttk.Label(body, text=description, style="Muted.TLabel", wraplength=480).pack(
            anchor="w", pady=(5, 18)
        )

    def home() -> None:
        panel("home", "Set up HomeMon", "Choose what this computer should do.")
        choices = [
            (
                "Host a dashboard",
                "Collect readings from this computer and your other devices.",
                host_page,
            ),
            (
                "Connect this device",
                "Send this computer's readings to a HomeMon host.",
                device_page,
            ),
            (
                "Workloads",
                "Monitor Docker containers or Kubernetes pods.",
                workload_page,
            ),
        ]
        if platform.system() == "Windows":
            choices.append(
                (
                    "Windows sensors",
                    "Read temperatures and fans from LibreHardwareMonitor.",
                    sensor_page,
                )
            )
        for title, description, action in choices:
            row = ttk.Frame(body, style="Card.TFrame", padding=(14, 10))
            row.pack(fill="x", pady=(0, 9))
            ttk.Button(row, text=title, command=action).pack(side="left", padx=(0, 12))
            ttk.Label(row, text=description, style="Card.TLabel", wraplength=262).pack(
                side="left", fill="x"
            )

    def back_button(parent: ttk.Frame) -> ttk.Button:
        button = ttk.Button(parent, text="Back", command=home)
        button.pack(side="left")
        controls.append(button)
        return button

    def sensor_page() -> None:
        panel(
            "sensors",
            "Windows sensors",
            "In LibreHardwareMonitor, turn on Options → Log Sensors and set Logging Interval to 5 seconds.",
        )
        setting = sensor_log_setting()
        folder = tk.StringVar()

        def read_folder() -> None:
            try:
                folder.set(setting.read_text(encoding="utf-8"))
            except OSError:
                folder.set("Choose the folder containing LibreHardwareMonitor.exe.")

        def choose() -> None:
            selected = filedialog.askdirectory(
                parent=root,
                mustexist=True,
                title="Choose the LibreHardwareMonitor app folder",
            )
            if not selected:
                return
            try:
                pairing.store(setting, selected.encode("utf-8"))
                read_folder()
                status.set("Sensor log folder saved.")
            except OSError as exc:
                status.set(str(exc))

        def clear() -> None:
            try:
                setting.unlink(missing_ok=True)
                read_folder()
                status.set("Sensor log folder cleared.")
            except OSError as exc:
                status.set(str(exc))

        read_folder()
        ttk.Label(body, textvariable=folder, wraplength=490).pack(
            anchor="w", pady=(0, 14)
        )
        actions = ttk.Frame(body)
        actions.pack(fill="x")
        back_button(actions)
        ttk.Button(
            actions, text="Choose folder", style="Primary.TButton", command=choose
        ).pack(side="left", padx=8)
        ttk.Button(actions, text="Clear folder", command=clear).pack(side="left")

    def workload_page() -> None:
        panel(
            "workloads",
            "Workloads",
            "Choose what this computer reports alongside its hardware.",
        )
        saved = workload_settings()
        docker_modes: dict[str, bool | str] = {
            "Local Docker (automatic)": "auto",
            "Active Docker context": True,
            "Off": False,
        }
        docker = tk.StringVar(
            value=next(
                label for label, value in docker_modes.items() if value == saved.docker
            )
        )
        context = tk.StringVar(value=saved.kube_context)
        namespace = tk.StringVar(value=saved.kube_namespace)
        ttk.Label(body, text="Docker monitoring").pack(anchor="w")
        ttk.Combobox(
            body, textvariable=docker, values=list(docker_modes), state="readonly"
        ).pack(fill="x")
        ttk.Label(
            body,
            text="Select Active Docker context to include a remote engine.",
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(3, 12))
        fields = ttk.Frame(body)
        fields.pack(fill="x")
        fields.columnconfigure(0, weight=1)
        ttk.Label(fields, text="Kubernetes context").grid(row=0, column=0, sticky="w")
        ttk.Label(fields, text="Namespace").grid(row=0, column=1, sticky="w")
        ttk.Entry(fields, textvariable=context).grid(
            row=1, column=0, sticky="ew", padx=(0, 12)
        )
        ttk.Entry(fields, textvariable=namespace, width=16).grid(
            row=1, column=1, sticky="ew"
        )
        ttk.Label(
            body,
            text="Leave the context empty to disable pod monitoring.",
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(5, 12))
        actions = ttk.Frame(body)
        actions.pack(fill="x")
        back_button(actions)

        def save() -> None:
            try:
                settings = WorkloadSettings(
                    docker_modes[docker.get()],
                    context.get().strip(),
                    namespace.get().strip(),
                )
                pairing.store(
                    workload_path, json.dumps(asdict(settings)).encode("utf-8")
                )
            except (OSError, ValueError) as exc:
                status.set(str(exc))
                return
            home()
            status.set("Workload settings saved.")

        ttk.Button(actions, text="Save", style="Primary.TButton", command=save).pack(
            side="left", padx=8
        )

    def device_page() -> None:
        paired = identity.exists()
        panel(
            "device",
            "Connect this device",
            "Send hardware readings to your HomeMon dashboard.",
        )
        entry = ttk.Entry(body)
        if not paired:
            ttk.Label(body, text="Connection code").pack(anchor="w", pady=(0, 4))
            entry.pack(fill="x")
            ttk.Label(
                body,
                text="Copy it from Find devices on the host dashboard.",
                style="Muted.TLabel",
            ).pack(anchor="w", pady=(5, 0))
            entry.focus_set()
            controls.append(entry)

        def connect() -> None:
            try:
                connection = None if identity.exists() else parse_code(entry.get())
            except ValueError as exc:
                status.set(str(exc))
                return

            def report() -> None:
                if connection:
                    pairing.bootstrap(
                        *connection,
                        identity_path=identity,
                        ca_path=ca,
                        status=notify,
                        stop=stop,
                    )
                saved = json.loads(identity.read_text(encoding="utf-8"))
                device_id = str(UUID(saved["id"]))
                notify("Waiting for the first reading...")
                run(
                    saved["url"],
                    device_id,
                    saved["token"],
                    directory / f"agent-{device_id}.db",
                    10,
                    1440,
                    stop=stop,
                    on_status=notify,
                    transport_security=ssl.create_default_context(cafile=str(ca)),
                    workloads=workload_settings(),
                )
                notify("Reporting paused.")

            status.set("Connecting...")
            start_job(report)

        def forget() -> None:
            if messagebox.askyesno(
                "Change server", "Forget the saved connection and pair again?"
            ):
                try:
                    identity.unlink(missing_ok=True)
                except OSError as exc:
                    status.set(str(exc))
                    return
                device_page()

        actions = ttk.Frame(body)
        actions.pack(fill="x", pady=(16, 0))
        back_button(actions)
        connect_button = ttk.Button(
            actions,
            text="Resume reporting" if paired else "Connect",
            style="Primary.TButton",
            command=connect,
        )
        connect_button.pack(side="left", padx=8)
        controls.append(connect_button)
        ttk.Button(actions, text="Pause", command=stop.set).pack(side="left")
        if paired:
            forget_button = ttk.Button(actions, text="Change server", command=forget)
            forget_button.pack(side="right")
            controls.append(forget_button)
        else:
            entry.bind("<Return>", lambda _: connect())

    def host_page() -> None:
        nonlocal host_actions, firewall_section, firewall_button
        panel(
            "host",
            "Host a dashboard",
            "Start HomeMon on this computer and open the dashboard in your browser.",
        )
        ttk.Label(body, text="Network address").pack(anchor="w", pady=(0, 4))
        local = "This computer only"
        interfaces = lan_addresses()
        address = tk.StringVar(value=interfaces[0] if interfaces else local)
        picker = ttk.Combobox(
            body, textvariable=address, values=[*interfaces, local], state="readonly"
        )
        picker.pack(fill="x")
        controls.append(picker)
        ttk.Label(
            body,
            text="Choose the address other devices use to reach this computer.",
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(5, 0))
        host_actions = ttk.Frame(body)
        host_actions.pack(fill="x", pady=(16, 0))
        back_button(host_actions)

        def launch() -> None:
            selected = address.get()
            if not migrations.joinpath("env.py").is_file():
                status.set(
                    "The server files are missing. Extract or download the complete HomeMon app."
                )
                return

            def start() -> None:
                url = host.start("" if selected == local else selected, notify)
                events.put(("open", url))
                host.report(
                    stop,
                    lambda message: notify(
                        "Dashboard ready. This computer is reporting."
                        if message.startswith("Connected")
                        else message
                    ),
                    workloads=workload_settings(),
                )

            start_job(start)

        start_button = ttk.Button(
            host_actions, text="Start server", style="Primary.TButton", command=launch
        )
        start_button.pack(side="left", padx=8)
        controls.append(start_button)
        ttk.Button(
            host_actions, text="Open dashboard", command=lambda: open_dashboard()
        ).pack(side="left")
        ttk.Button(host_actions, text="Stop server", command=lambda: stop_host()).pack(
            side="right"
        )
        firewall_section = ttk.Frame(body)
        firewall_button = ttk.Button(
            firewall_section, text="Allow local devices", command=request_firewall
        )
        firewall_button.pack(side="left")
        ttk.Label(
            firewall_section,
            textvariable=firewall_status,
            style="Muted.TLabel",
            wraplength=325,
        ).pack(side="left", padx=(12, 0))

    def request_firewall() -> None:
        rule = host.firewall_rule
        if not host_running or rule is None or firewall_button is None:
            return
        firewall_button.state(["disabled"])
        firewall_status.set("Approve the system prompt to allow this local network.")

        def apply() -> None:
            try:
                allow_local_devices(rule)
            except subprocess.TimeoutExpired:
                message = "The administrator prompt timed out. Try again."
            except (ValueError, OSError) as exc:
                message = str(exc)
            else:
                message = (
                    "Local devices can connect. Approve each device in the dashboard."
                )
            events.put(("firewall", message))

        threading.Thread(target=apply, daemon=True).start()

    def open_dashboard() -> None:
        nonlocal dashboard
        try:
            dashboard = dashboard or host.dashboard_url()
        except (OSError, ValueError, KeyError):
            status.set("Start the server before opening its dashboard.")
            return
        try:
            opener = shutil.which("xdg-open") if platform.system() == "Linux" else None
            if opener:
                subprocess.Popen([opener, dashboard], env=host.env)
            elif not webbrowser.open(dashboard):
                status.set("Set a default browser, then click Open dashboard again.")
        except (OSError, webbrowser.Error) as exc:
            status.set(f"Could not open the browser: {exc}")

    def stop_host() -> None:
        nonlocal close_after_work
        if worker is not None and worker.is_alive():
            if not host_running:
                status.set(
                    "Wait for HomeMon to finish starting before stopping the server."
                )
                return
            stop.set()
            close_after_work = True
            return

        def shutdown() -> None:
            notify("Stopping server...")
            host.stop()
            events.put(("stopped", None))
            notify("Server stopped. Your readings are saved.")

        start_job(shutdown)

    def tick() -> None:
        nonlocal dashboard, host_running, close_after_work
        while True:
            try:
                kind, value = events.get_nowait()
            except queue.Empty:
                break
            if kind == "status":
                status.set(str(value).replace("…", "...").replace(" · ", " - "))
            elif kind == "open":
                host_running = True
                dashboard = str(value)
                if host.firewall_rule and firewall_section:
                    firewall_status.set(
                        "One-time setup if your firewall blocks devices."
                    )
                    firewall_section.pack(fill="x", pady=(15, 0))
                open_dashboard()
            elif kind == "stopped":
                dashboard = ""
                host_running = False
                if firewall_section:
                    firewall_section.pack_forget()
            elif kind == "firewall":
                firewall_status.set(str(value))
                if firewall_button:
                    firewall_button.state(["!disabled"])
            elif kind == "finished":
                set_busy(False)
                if current == "device" and identity.exists() and len(controls) > 2:
                    previous = status.get()
                    device_page()
                    status.set(previous)
                if close_after_work:
                    close_after_work = False
                    root.after(100, stop_host)
        root.after(120, tick)

    def close() -> None:
        if (
            current == "host"
            and worker is not None
            and worker.is_alive()
            and not host_running
        ):
            status.set("Wait for HomeMon to finish starting before closing it.")
            return
        stop.set()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", close)
    home()
    if "--self-test" in sys.argv:
        if not migrations.joinpath("env.py").is_file():
            raise RuntimeError("Missing bundled server files")
        if title_font.measure("HomeMon") <= brand_font.measure("HomeMon"):
            raise RuntimeError("Desktop fonts cannot be scaled")
        root.update()
        host_page()
        root.update()
        device_page()
        root.update()
        workload_page()
        root.update()
        if platform.system() == "Windows":
            sensor_page()
            root.update()
        if parse_code("https://127.0.0.1:8443 " + "a" * 64)[1] != "a" * 64:
            raise RuntimeError("The desktop could not parse the connection code")
        collector = (
            WindowsCollector() if platform.system() == "Windows" else LinuxCollector()
        )
        sample = collector.collect()
        for key in (
            "cpu.utilization",
            "memory.utilization",
            "storage.root.utilization",
        ):
            if sample.readings[key].value is None:
                raise RuntimeError(f"Missing desktop reading: {key}")
        if platform.system() == "Windows":
            if not any(key.startswith("cpu.logical") for key in sample.readings):
                raise RuntimeError("Missing Windows logical CPU readings")
            if sample.readings["memory.available"].value is None:
                raise RuntimeError("Missing Windows available memory")
        with TemporaryDirectory(prefix="homemon-launch-test-") as temporary:
            probe = NativeHost(Path(temporary), migrations)
            try:
                base = probe.start("", lambda _: None).split("#", 1)[0]
                with httpx.Client(base_url=base, trust_env=False, timeout=5) as client:
                    if client.get("health/ready").raise_for_status().json() != {
                        "status": "ready"
                    }:
                        raise RuntimeError("The bundled desktop server is not ready")
                    if not client.get("").raise_for_status().text:
                        raise RuntimeError("The bundled desktop dashboard is empty")
                    sample_received = threading.Event()
                    deadline = threading.Timer(8, sample_received.set)

                    def first_sample(message: str) -> None:
                        if message.startswith("Connected"):
                            sample_received.set()

                    deadline.start()
                    try:
                        probe.report(sample_received, first_sample)
                    finally:
                        deadline.cancel()
                    devices = (
                        client.get("data/devices", headers={"X-HomeMon-Dashboard": "1"})
                        .raise_for_status()
                        .json()
                    )
                    if len(devices) != 1 or not devices[0]["latest"]:
                        raise RuntimeError(
                            "The bundled sender did not deliver telemetry"
                        )
            finally:
                probe.stop()
        root.destroy()
        return
    root.after(120, tick)
    root.mainloop()


if __name__ == "__main__":
    main()
