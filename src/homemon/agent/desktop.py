"""Windowed sender for the Windows and Linux desktop bundles."""

import json
import os
import platform
import queue
import re
import shlex
import sqlite3
import ssl
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk
from uuid import UUID

import httpx

from homemon.agent import pairing
from homemon.agent.collectors import LinuxCollector
from homemon.agent.runner import run
from homemon.agent.windows import WindowsCollector


def data_dir() -> Path:
    if platform.system() == "Windows":
        return (
            Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
            / "HomeMon"
        )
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
        raise ValueError("Open the downloaded HomeMon Agent app to create a shortcut.")
    target = str(Path(sys.executable).resolve())
    if platform.system() == "Windows":
        script = (
            "$shell=New-Object -ComObject WScript.Shell;"
            "$path=Join-Path ([Environment]::GetFolderPath('DesktopDirectory')) 'HomeMon Agent.lnk';"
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
        "[Desktop Entry]\nType=Application\nName=HomeMon Agent\n"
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
    ca = directory / "pair-ca.pem"
    events: queue.SimpleQueue[tuple[str, bool]] = queue.SimpleQueue()
    stop = threading.Event()
    root = tk.Tk()
    root.title("HomeMon Agent")
    root.minsize(450, 245)
    root.columnconfigure(0, weight=1)
    frame = ttk.Frame(root, padding=24)
    frame.grid(sticky="nsew")
    frame.columnconfigure(0, weight=1)
    ttk.Label(frame, text="HomeMon Agent", font=("TkDefaultFont", 16, "bold")).grid(
        row=0, sticky="w"
    )
    ttk.Label(
        frame, text="Paste the connection code from your server’s Find devices page."
    ).grid(row=1, sticky="w", pady=(12, 5))
    code = ttk.Entry(frame, width=52)
    code.grid(row=2, sticky="ew")
    status = tk.StringVar(value="Ready to connect")
    ttk.Label(frame, textvariable=status, wraplength=410).grid(
        row=4, sticky="w", pady=(12, 0)
    )
    threaded: threading.Thread | None = None

    def notify(message: str) -> None:
        events.put((message, False))

    def work(connection: tuple[str, str] | None) -> None:
        try:
            if connection is not None:
                pairing.bootstrap(
                    *connection,
                    identity_path=identity,
                    ca_path=ca,
                    status=notify,
                    stop=stop,
                )
            joined = json.loads(identity.read_text(encoding="utf-8"))
            device_id = str(UUID(joined["id"]))
            notify("Waiting for the server to accept the first sample…")
            run(
                joined["url"],
                device_id,
                joined["token"],
                directory / f"agent-{device_id}.db",
                10,
                1440,
                stop=stop,
                on_status=notify,
                transport_security=ssl.create_default_context(cafile=str(ca)),
            )
            events.put(("Stopped", True))
        except httpx.HTTPStatusError as exc:
            events.put((f"Pairing failed · HTTP {exc.response.status_code}", True))
        except httpx.RequestError:
            events.put(
                (
                    "Cannot reach the server. Check the connection code and your network.",
                    True,
                )
            )
        except (OSError, ValueError, KeyError, sqlite3.Error) as exc:
            events.put((f"Could not connect · {exc}", True))

    def connect() -> None:
        nonlocal threaded
        if threaded is not None and threaded.is_alive():
            return
        try:
            connection = None if identity.exists() else parse_code(code.get())
        except ValueError as exc:
            status.set(str(exc))
            return
        stop.clear()
        connect_button.state(["disabled"])
        forget_button.state(["disabled"])
        code.state(["disabled"])
        status.set("Connecting…")
        threaded = threading.Thread(target=work, args=(connection,), daemon=True)
        threaded.start()

    def forget() -> None:
        if not messagebox.askyesno(
            "Change server",
            "Forget this connection? You’ll need a new approval to connect again.",
        ):
            return
        try:
            identity.unlink(missing_ok=True)
        except OSError as exc:
            status.set(f"Could not clear the connection · {exc}")
            return
        forget_button.state(["disabled"])
        code.state(["!disabled"])
        code.delete(0, tk.END)
        code.focus_set()
        status.set("Ready to connect")

    def shortcut() -> None:
        try:
            create_shortcut()
            status.set(
                "Shortcut created. On Linux, look for HomeMon Agent in your app menu."
            )
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            status.set(f"Could not create shortcut · {exc}")

    buttons = ttk.Frame(frame)
    buttons.grid(row=3, sticky="w", pady=(10, 0))
    connect_button = ttk.Button(buttons, text="Connect", command=connect)
    connect_button.pack(side="left")
    ttk.Button(buttons, text="Stop", command=stop.set).pack(side="left", padx=5)
    ttk.Button(buttons, text="Create shortcut", command=shortcut).pack(side="left")
    forget_button = ttk.Button(buttons, text="Change server", command=forget)
    forget_button.pack(side="left", padx=(5, 0))
    forget_button.state(["!disabled"] if identity.exists() else ["disabled"])

    def tick() -> None:
        while True:
            try:
                message, finished = events.get_nowait()
            except queue.Empty:
                break
            status.set(message)
            if finished:
                connect_button.state(["!disabled"])
                forget_button.state(
                    ["!disabled"] if identity.exists() else ["disabled"]
                )
                code.state(["!disabled"] if not identity.exists() else ["disabled"])
        root.after(125, tick)

    def close() -> None:
        stop.set()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", close)
    if "--self-test" in sys.argv:
        root.update()
        assert parse_code("https://127.0.0.1:8443 " + "a" * 64)[1] == "a" * 64
        collector = (
            WindowsCollector() if platform.system() == "Windows" else LinuxCollector()
        )
        sample = collector.collect()
        for key in (
            "cpu.utilization",
            "memory.utilization",
            "storage.root.utilization",
        ):
            assert sample.readings[key].value is not None, key
        root.destroy()
        return
    if identity.exists():
        root.after(0, connect)
    root.after(125, tick)
    root.mainloop()


if __name__ == "__main__":
    main()
