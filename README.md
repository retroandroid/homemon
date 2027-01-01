# HomeMon

## Install HomeMon

Windows and Linux desktop downloads are temporarily archived while their
third-party notices are reviewed. To run HomeMon from source on Linux, clone
this repository and run `./start` with Docker Compose installed. See the
[deployment guide](docs/deployment.md) for LAN setup.

### If you already have the Windows app (x64)

Extract `homemon-windows-x64.7z`. Windows 11 24H2 and later can open it in File Explorer.
On older Windows versions, use an archive manager with 7z support. Double-click
**HomeMon.exe** from the extracted folder.

The Windows agent reports CPU, RAM, system drive usage and network counters.
Temperature and vendor-specific GPU sensors require a supported provider.

### If you already have the Linux app (x64)

Extract `homemon-linux-x64.tar.xz` with your archive manager. Double-click
**HomeMon**.

The Linux archive supports desktops with glibc 2.35 or newer and X11 or
XWayland, including Ubuntu 22.04+, Debian 12+, Linux Mint 21+, Fedora 43+,
and Arch-based desktops such as CachyOS.

## Host a dashboard

Open HomeMon, select **Host a dashboard**, and click **Start server**. The
desktop host runs under your account without Docker or administrator access.
HomeMon opens the browser dashboard and starts collecting this computer's
readings. Select a LAN address to pair other devices, or use **This computer
only** for local monitoring. Keep the app open while hosting. **Stop server**
saves your history in the app's user data folder.

If devices cannot reach the host, click **Allow local devices** in the HomeMon
desktop window and approve the system prompt once. This works with UFW and a
graphical Polkit agent on Linux, and with Windows Firewall on a network marked
**Private**. On a managed computer, an administrator may need to allow it.
After setup, approve each new device in **Find devices**.

Existing Docker hosts can continue using the checkout and `./start lan`.
The desktop host uses its own local database, so devices moving from a Docker
host need one approval on the desktop host.

## Connect a device

Open the same app on the other computer and select **Connect this device**.

1. In **Find devices** on the main host, copy the connection code.
2. Paste it into HomeMon and click **Connect**.
3. Approve the matching code on the main host.

Keep HomeMon open on computers that send readings. Click **Create shortcut**
to add a launcher. Devices that only send readings do not need Docker.

For a headless Linux install, run `./start lan` on the host. Run `./join`
with the connection code on a sender. See [deployment](docs/deployment.md),
[sensors and VMs](docs/sensors.md), and [backups](docs/operations.md).

## Contribute

HomeMon is licensed under the [MIT License](LICENSE). See [how to contribute](CONTRIBUTING.md)
or [report a security issue privately](SECURITY.md).
