"""Click the real Windows desktop controls on the hosted Windows runner."""

import json
import secrets
import sys
import time
import tkinter as tk
from pathlib import Path
from tkinter import ttk

from homemon.agent import desktop
from homemon.agent.firewall import firewall_for
from homemon.agent.native_host import listen


def main() -> None:
    state, address = Path(sys.argv[1]), sys.argv[2]
    with listen(address, 0) as listener:
        port = int(listener.getsockname()[1])
    rule = firewall_for(address, port)
    if rule is None:
        raise RuntimeError("The runner needs a private IPv4 address.")
    (state / "expected.json").write_text(
        json.dumps(
            {
                "name": rule.windows_rule_name(),
                "address": str(rule.address),
                "subnet": str(rule.subnet),
                "subnet_mask": f"{rule.subnet.network_address}/{rule.subnet.netmask}",
                "port": rule.port,
            }
        )
    )
    host_state = state / "native-host"
    host_state.mkdir()
    (host_state / "host.json").write_text(
        json.dumps(
            {
                "token": secrets.token_hex(32),
                "setup": secrets.token_hex(32),
                "lan_port": port,
            }
        )
    )

    # Test isolation and browser suppression only. The launcher still runs the
    # normal server, opens the native firewall backend and displays its result.
    desktop.data_dir = lambda: state
    desktop.webbrowser.open = lambda *_args, **_kwargs: True
    original_tk = tk.Tk
    completed = False

    def test_root():
        root = original_tk()
        deadline = time.monotonic() + 65

        def widgets(parent):
            for child in parent.winfo_children():
                yield child
                yield from widgets(child)

        def button(label):
            return next(
                (
                    child
                    for child in widgets(root)
                    if isinstance(child, ttk.Button) and child.cget("text") == label
                ),
                None,
            )

        def status():
            return " ".join(
                str(root.getvar(child.cget("textvariable")))
                for child in widgets(root)
                if isinstance(child, ttk.Label) and child.cget("textvariable")
            )

        def until(predicate, success):
            if predicate():
                success()
            elif time.monotonic() < deadline:
                root.after(100, lambda: until(predicate, success))
            else:
                print(f"Timed out waiting for the UI: {status()}", file=sys.stderr)
                root.destroy()

        def finish():
            nonlocal completed
            completed = True
            root.destroy()

        def stop_host():
            button("Stop server").invoke()
            until(lambda: "Server stopped" in status(), finish)

        def approve_then(next_action):
            action = button("Allow local devices")
            action.invoke()
            until(
                lambda: (
                    "Local devices can connect" in status()
                    and not action.instate(["disabled"])
                ),
                next_action,
            )

        def start_host():
            button("Host a dashboard").invoke()
            picker = next(
                child for child in widgets(root) if isinstance(child, ttk.Combobox)
            )
            picker.set(address)
            button("Start server").invoke()
            until(
                lambda: button("Allow local devices").winfo_ismapped(),
                lambda: approve_then(lambda: approve_then(stop_host)),
            )

        root.after(100, start_host)
        return root

    desktop.tk.Tk = test_root
    desktop.main()
    if not completed:
        raise RuntimeError("The Windows firewall action did not report success.")


if __name__ == "__main__":
    main()
