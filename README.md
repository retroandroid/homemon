# HomeMon

## Main host

Install Docker Compose, then run this from the HomeMon checkout:

```sh
./start lan
```

Open the **private dashboard link printed in the terminal**. The server starts
reporting its own hardware automatically. Run `./start dashboard` to see the
private link again. Keep the link on the main host.

## Install HomeMon Agent

Open **Releases** in the repository sidebar and choose the file for your
platform under **Assets**.

### Windows (x64)

Extract `homemon-agent-windows-x64.zip`. Double-click
**HomeMon-Agent.exe** from the extracted folder.

The Windows agent reports CPU, RAM, system drive usage and network counters.
Temperature and vendor-specific GPU sensors require a supported provider.

### Linux (x64)

Extract `homemon-agent-linux-x64.tar.gz` with your archive manager. Double-click
**HomeMon-Agent** from the extracted folder.

The Linux archive supports desktops with glibc 2.35 or newer and X11 or
XWayland, including Ubuntu 22.04+, Debian 12+, Linux Mint 21+, Fedora 43+,
and Arch-based desktops such as CachyOS.

## Connect the device

1. In **Find devices** on the main host, copy the connection code.
2. Paste it into **HomeMon Agent** and click **Connect**.
3. Approve the matching code on the main host.

Keep the app open while you want it to send readings. Click **Create shortcut**
to add a launcher, then reopen the app after a restart to reconnect automatically.
On Linux the launcher also appears in the applications menu.
For a Linux machine without a desktop, run `./join` followed by the
connection code from the HomeMon checkout.

Use `./start lan SERVER_IP` if the server picked the wrong network interface.
Use `./start` for local-only mode and `./start stop` to stop the server and keep
its data. [Deployment](docs/deployment.md) · [Sensors and VMs](docs/sensors.md) ·
[Backups](docs/operations.md)
