# HomeMon

## Main host

Install Docker Compose, then run this from the HomeMon checkout:

```sh
./start lan
```

Open the **private dashboard link printed in the terminal**. The server starts
reporting its own hardware automatically. Run `./start dashboard` to see the
private link again. Keep the link on the main host.

## Add a device

Download the **HomeMon Agent** archive for Windows or Linux from the GitHub
Actions build artifacts or a tagged release. Extract it and double-click
**HomeMon-Agent**.

Use `homemon-agent-linux-x64.tar.gz` on 64-bit Linux desktops with glibc 2.35
or newer and X11 or XWayland. One archive covers Ubuntu 22.04+, Debian 12+,
Linux Mint 21+, Fedora 43+, and Arch-based desktops such as CachyOS.

1. In **Find devices** on the main host, copy the connection code.
2. Paste it into **HomeMon Agent** and click **Connect**.
3. Approve the matching code on the main host.

Keep the app open while you want it to send readings. Click **Create shortcut**
to add a launcher, then reopen the app after a restart to reconnect automatically.
On Linux the launcher also appears in the applications menu.
For a Linux machine without a desktop, run `./join` followed by the
connection code from the HomeMon checkout.

The Windows agent reports CPU, RAM, system drive usage and network counters.
Temperature and vendor-specific GPU sensors require a supported provider.

Use `./start lan SERVER_IP` if the server picked the wrong network interface.
Use `./start` for local-only mode and `./start stop` to stop the server and keep
its data. [Deployment](docs/deployment.md) · [Sensors and VMs](docs/sensors.md) ·
[Backups](docs/operations.md)
