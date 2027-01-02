# HomeMon

**A self-hosted dashboard for the computers and workloads on your home network.**

[![Main checks](https://github.com/retroandroid/homemon/actions/workflows/main.yml/badge.svg?branch=main)](https://github.com/retroandroid/homemon/actions/workflows/main.yml)
[![MIT License](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

![HomeMon dashboard showing processor, graphics, motherboard and memory readings alongside a CPU temperature history chart](docs/images/dashboard.webp)

*HomeMon dashboard with example telemetry.*

## Get started

Open **Releases** in the GitHub sidebar and choose the archive for your platform under **Assets**. Extract it and open HomeMon. The same app can host the dashboard or report readings from another computer.

| Platform | Archive | Open |
| --- | --- | --- |
| Windows x64 | `homemon-windows-x64.7z` | **HomeMon.exe** |
| Linux x64 | `homemon-linux-x64.tar.xz` | **HomeMon** |

<details>
<summary>Desktop requirements</summary>

- **Windows** uses the Microsoft Visual C++ runtime. Windows 11 24H2 and later can extract the archive in File Explorer. On older Windows versions, use an archive manager with 7z support. [Microsoft x64 Visual C++ Redistributable](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist)
- **Linux** needs glibc 2.35 or newer and X11 or XWayland. Supported desktops include Ubuntu 22.04+, Debian 12+, Linux Mint 21+, Fedora 43+, and Arch-based distros such as CachyOS.

</details>

### Host the dashboard

On your main computer, choose **Host a dashboard** and click **Start server**. HomeMon opens the dashboard in your browser and automatically monitors the host itself.

Choose a LAN address if you want to connect other computers. If they cannot reach the host, click **Allow local devices** and approve the system prompt.

### Connect another computer

1. On the host dashboard, open **Find devices** and copy the connection code.
2. On the other computer, open HomeMon, select **Connect this device**, paste the code, and click **Connect**.
3. On the host, approve the matching request in **Find devices**.

Keep HomeMon open while it hosts or reports. Use **Create shortcut** to launch it again from your desktop.

## What you can monitor

| View | Readings |
| --- | --- |
| **Computers** | CPU, RAM, disk and network usage, plus available temperatures, fans, clocks, and power sensors |
| **VirtualBox VMs** | Individual guest CPU, RAM, disk, and network readings where the host can provide them |
| **Docker containers** | State, CPU, memory, and cumulative network and block I/O |
| **Kubernetes pods** | Phase, readiness, and restarts. CPU and RAM are available through Metrics Server or a compatible Metrics API |

HomeMon detects a running local Docker engine on the computer running the desktop app. Open **Workloads** to change Docker monitoring or enter a Kubernetes context and namespace. Use **View** in the dashboard to switch between the host and its workloads. [Workload setup and sensor requirements](docs/sensors.md)

## Headless server

From a HomeMon checkout on a Linux server with Docker Compose, run `./start lan`. Use the dashboard to pair devices. [Deployment guide](docs/deployment.md) · [Backups and restore](docs/operations.md)

## Contribute

[Contribution guide](CONTRIBUTING.md) · [Report a security issue](SECURITY.md) · [MIT License](LICENSE)

Desktop releases include third-party notices and the corresponding license texts.
