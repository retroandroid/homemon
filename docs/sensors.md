# Sensor integrity and support

| Capability | Current Linux implementation | Limitations |
|---|---|---|
| CPU identity, utilization, clock | proc/cpuinfo, psutil CPU deltas, cpufreq | First utilization covers a short priming interval; frequency may be absent |
| RAM, root storage | psutil meminfo/statvfs | Root filesystem usage; not per-mount utilization |
| Storage hardware | sysfs block model and 512-byte sector count | RAID/USB/virtual disks may not expose model |
| CPU temperatures | hwmon coretemp/k10temp temp*_input and labels | Kernel module/access required; never load modules automatically |
| AMD GPU identity/utilization/VRAM/clock | DRM vendor 0x1002, gpu_busy_percent, mem_info_vram_*, read pp_dpm_sclk | Accessible driver files only; no GPU marketing-name database |
| Temperature, RPM, component power | hwmon temp, fan, power input/average; kernel labels retained | Units converted from kernel ABI; no invented fallback |
| CPU package power | Readable RAPL package energy counter delta / monotonic interval | No permissions escalation; first reading and observed reset/wrap unavailable; very long sampling gaps may miss multiple counter wraps; TDP is not power |
| Whole-device wall power | Explicitly unavailable | Requires an authorized smart-plug adapter; component watts cannot replace wall watts |
| Interface totals/rates | psutil /proc/net/dev, monotonic delta | Includes LAN, VPN, virtual traffic; sums can double-count |
| Network hardware/link | sysfs driver/MAC, psutil link speed | Query denied or driver absence yields a reason |
| Wi-Fi signal/link | /proc/net/wireless, optional `iw dev IFACE link` | No SSID/BSSID collection; iw may need narrowly scoped permission; PHY rate is not throughput |
| Availability/uptime | Server receipt time and host boot time | No ping scans; availability means agent contact |
| Windows / NVIDIA | Collector protocol only | Not implemented |
| Router per-device traffic | Collector protocol only | Not implemented; no network discovery or packet capture |
| Smart plugs | Collector protocol only | Not implemented; only documented read-only authorized APIs allowed |

The CachyOS i5-14600KF/RX 6950 XT host has been sampled locally; this proves accessible collection paths, not every physical sensor. Fixtures cover AMD-style hwmon units and counter resets. Containers, virtual machines, denied ioctls and kernel configuration can hide interfaces/sensors. Missing data stays null with a reason. Generic hwmon names preserve their source and scope rather than guessing that every reported watt is CPU package or wall power.

The host agent runs without root or capabilities. Read-only sysfs exports are normally enough for coretemp/amdgpu. Do not grant broad sudo, CAP_SYS_ADMIN or GPU tuning rights. If a particular sensor is root-readable only, prefer leaving it unavailable; document and narrowly review a udev read permission before enabling it. Never change clocks, voltages, fan curves, power limits, interface settings or router configuration. `iw` is invoked only with `dev NAME link`, no shell interpolation.

## VirtualBox guests

Run `VBoxManage list vms` as the account that owns the VirtualBox inventory. Set
`HOMEMON_VBOX_IDS` to a comma-separated list of VM UUIDs in the host agent's
environment and restart the agent. The dashboard's Host selector opens each
guest's resource view and history. Telemetry stays under the host's enrolled
device, and UUIDs preserve history across guest renames.

Each VM shows its state, configured OS, vCPU count, assigned RAM and VRAM,
adapter modes, and the capacity and host size of attached disk images where
readable. Image size covers the attached images and can exclude snapshot parents
and saved-state files. For running VMs the agent uses the matching Linux VM
process for CPU, resident RAM and disk I/O. CPU at 100% represents one host core.
Those counters include hypervisor overhead and host caching effects. Adapter
rates appear when VirtualBox exposes public adapter byte counters. The agent
avoids the legacy performance metrics query because it crashed VBoxSVC 7.2.24
during an isolated test on CachyOS.
Guest filesystem usage and guest OS memory utilization require an agent inside
the VM. Live readings for stopped guests and inaccessible counters show as
unavailable.

VirtualBox queries run under the host agent's account and require access to
that account's VM inventory. The collector uses read-only VBoxManage queries
and keeps its output compatible with existing telemetry storage.

When the VirtualBox management service exposes public byte counters, the
agent prefers virtual storage and adapter rates calculated from those
counters. The first sample, counter resets, and changes in the devices
contributing to a counter require a fresh pair of samples. If a verified
VM process is active while the management service reports a stopped or
unknown state, the dashboard labels the state as unconfirmed and shows
the process counters it can access.

The browser dashboard groups kernel measurements into components and keeps
their original sensor labels available in the details. On Linux, hwmon
temperature, fan speed, fan duty, clock, voltage, current, energy, power and
humidity channels are collected where readable. The agent also collects
thermal zones, reported power-supply endpoints, logical CPU loads and
per-block-device read/write rates. Board and USB power channels retain their
source labels. They cannot identify an unlabeled VRM or measure a PSU's wall
input. A device without readable telemetry appears as unavailable.

The browser starts on a device picker. A device's available guests are listed
below it and in the host view's **View** selector. Use the Light/Dark button
in the header to change the theme. The browser saves that preference locally.

Set `HOMEMON_VBOX_POLL=0` alongside `HOMEMON_VBOX_IDS` to keep selected guests
in the picker while VirtualBox live polling is paused. This mode reads the
local registry for guest names and reports live readings as unavailable
without invoking VBoxManage. Names come from configuration filenames in this
mode. Existing history remains available within the API history window.

Use `HOMEMON_VBOX_LIVE_IDS` to limit live polling to a subset of the allowed
VM UUIDs. Other guests remain visible with a paused state. VirtualBox 7.2
returns its public disk and adapter counters in XML. HomeMon queries those
counters without resetting them. If VirtualBox returns an IPC abort, the
agent pauses further management queries until it is restarted.


The Docker quick start includes a server reporter on Linux. It reads CPU,
memory, network counters and accessible hardware sensors from the host.
Its root filesystem reading describes the container filesystem and storage
backing it. Use a host-installed agent for guest inventory, host filesystem
views, or sensors that require additional host permissions.

## Workload monitoring

The desktop launcher checks the active Docker context for a local engine by
default. Start Docker Engine or Docker Desktop on the computer that runs the
containers, then open that computer in the dashboard. To monitor a remote
context you already control, choose **Active Docker context** under
**Workloads**. The agent needs the Docker CLI and existing engine access.
Running containers show CPU,
memory, memory limit, network byte totals and block I/O byte totals where
Docker provides them. Stopped containers show their state.

For Kubernetes, enter your existing kubeconfig context and one namespace.
The agent needs `kubectl` and permission to list `pods` and
`pods.metrics.k8s.io` in that namespace. Use a namespace-scoped, read-only
context. Pods show phase, ready containers and restart totals. CPU and
working-set memory require Metrics Server or a compatible Metrics API
provider. Kubernetes Metrics API readings do not include network or disk I/O.

Headless agents can opt in using `HOMEMON_MONITOR_DOCKER=1`,
`HOMEMON_KUBE_CONTEXT` and `HOMEMON_KUBE_NAMESPACE` (defaults to `default`).
Set these variables on the existing host-installed agent before you start
it. The Docker Compose quick start does not mount the Docker engine socket
or the host's kubeconfig. Use an agent running on the host OS to collect
workloads when the dashboard runs in Compose.

The device picker and the **View** menu list workloads under the device
reporting them. Up to 64 containers and 64 pods are included per device
sample. Docker lists running containers first.

## Windows hardware readings

The Windows collector reports CPU usage per logical processor, available and
used RAM, local fixed drives, battery readings, and disk I/O when Windows
exposes those counters. It reads processor, motherboard, and graphics names
from Windows CIM. Supported graphics drivers expose load through WDDM
performance counters. The dashboard uses available readings when a
temperature channel is absent.

### Temperatures and fans

1. Download the current official [LibreHardwareMonitor release](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/releases/latest),
   extract it to a folder you can write to, and open it. Confirm that the
   temperatures and fan RPM you want appear in the app.
2. Turn on **Options → Log Sensors** and set **Logging Interval** to **5s**.
3. In the HomeMon launcher, select **Windows sensors → Choose folder** and
   choose the folder containing `LibreHardwareMonitor.exe`. Keep both apps
   running while readings are collected.

HomeMon imports the latest complete row from the local sensor log. Older
installations that already publish sensors through WMI remain supported.
