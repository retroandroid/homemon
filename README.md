# HomeMon

## Install HomeMon

Open **Releases** in the repository sidebar and choose the file for your
platform under **Assets**.

### Windows (x64)

Extract `homemon-windows-x64.zip`. Double-click **HomeMon.exe**.

The Windows agent reports CPU, RAM, system drive usage and network counters.
Temperature and vendor-specific GPU sensors require a supported provider.

### Linux (x64)

Extract `homemon-linux-x64.tar.gz` with your archive manager. Double-click
**HomeMon**.

The Linux archive supports desktops with glibc 2.35 or newer and X11 or
XWayland, including Ubuntu 22.04+, Debian 12+, Linux Mint 21+, Fedora 43+,
and Arch-based desktops such as CachyOS.

## Host a dashboard

Install and start Docker Desktop with Linux containers on Windows, or Docker
Engine with Compose on Linux. Open HomeMon, select **Host a dashboard**, and
click **Start server**. The first start downloads the Docker dependencies.
HomeMon opens the browser dashboard and starts collecting this computer's
readings. Choose **This computer only** if you don't want to connect other devices.
Use **Stop server** to stop the containers and keep your history.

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
