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
