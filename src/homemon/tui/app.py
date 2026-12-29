import math
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from textual import work
from textual.app import App, ComposeResult
from textual.containers import Horizontal, VerticalScroll
from textual.widgets import (
    DataTable,
    Footer,
    Header,
    Input,
    Select,
    Sparkline,
    Static,
)

from homemon.agent.runner import validate_url

HOST_METRICS = [
    ("CPU • %", "cpu.utilization"),
    ("RAM • %", "memory.utilization"),
    ("Interface RX • B/s", "network.rx"),
    ("Interface TX • B/s", "network.tx"),
]
VM_METRICS = [
    ("Process CPU • %", "cpu"),
    ("Resident RAM • MiB", "rss"),
    ("Disk reads • B/s", "read"),
    ("Disk writes • B/s", "write"),
    ("Adapter RX • B/s", "rx"),
    ("Adapter TX • B/s", "tx"),
    ("Disk images • MiB", "allocated"),
]


def vm_lines(sample: dict[str, Any], prefix: str) -> list[str]:
    specs = sample["specs"]
    lines = [
        f"{specs[prefix + 'name']} • {specs.get(prefix + 'state', 'unknown')}",
        prefix[3:-1],
        specs.get(prefix + "os", ""),
        specs.get(prefix + "adapters", ""),
        "",
    ]
    for name, key in [
        ("Assigned CPUs", "vcpus"),
        ("Assigned RAM", "ram"),
        ("Video RAM", "vram"),
        ("Disk capacity", "capacity"),
        ("Image size on host", "allocated"),
        *VM_METRICS[:-1],
    ]:
        reading = sample["readings"].get(prefix + key, {})
        value = reading.get("value")
        display = (
            f"{value:,.2f} {reading['unit']}"
            if value is not None
            else "N/A — " + reading.get("reason", "Unavailable")
        )
        lines.append(f"{name.split(' • ')[0]}: {display}")
    return lines + [
        "",
        "CPU 100% = one host core. RAM and disk I/O include VM process overhead. Image size excludes unattached snapshots.",
    ]


class Dashboard(App[None]):
    AUTO_FOCUS = "#devices"
    TITLE = "HomeMon • enrolled network"
    CSS = """
    Screen { background: #0a111e; color: #d5e4f7; }
    Header { background: #14243b; }
    #summary { height: 3; padding: 1 2; color: #53dbc7; }
    #search { margin: 0 1; }
    #body { height: 1fr; }
    DataTable { width: 42%; margin: 1; background: #101c2e; }
    #detail { width: 58%; padding: 1 2; border: round #274462; }
    #info { height: auto; }
    Sparkline { height: 4; color: #53dbc7; margin: 1 0; }
    #status { height: 2; padding: 0 2; color: #f5be67; }
    """
    BINDINGS = [
        ("q", "quit", "Quit"),
        ("r", "refresh", "Refresh"),
        ("/", "search", "Search"),
    ]

    def __init__(
        self, url: str = "http://localhost:8000", token: str = "", demo: bool = False
    ) -> None:
        super().__init__()
        validate_url(url)
        self.url, self.token, self.demo = url, token, demo
        self.devices: list[dict[str, Any]] = []
        self.selected: str | None = None
        self.subjects: list[tuple[str, str]] = []
        self.chart_prefix = ""

    def compose(self) -> ComposeResult:
        yield Header()
        yield Static("Connecting…", id="summary")
        yield Input(placeholder="Search enrolled devices  /", id="search")
        with Horizontal(id="body"):
            yield DataTable(id="devices", cursor_type="row")
            with VerticalScroll(id="detail"):
                yield Select(
                    [("Host", "host")], value="host", allow_blank=False, id="subject"
                )
                yield Select(
                    HOST_METRICS,
                    value="cpu.utilization",
                    allow_blank=False,
                    id="metric",
                )
                yield Sparkline([], id="history")
                yield Static("Select a device", id="info", markup=False)
        yield Static("", id="status")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one(DataTable).add_columns("Device", "State", "CPU", "Alerts")
        self.set_interval(5, self.action_refresh)
        self.action_refresh()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.query_one(DataTable).focus()

    def action_search(self) -> None:
        self.query_one(Input).focus()

    @work(exclusive=True)
    async def action_refresh(self) -> None:
        try:
            if self.demo:
                self.devices = demo_devices()
            else:
                async with httpx.AsyncClient(
                    timeout=5, headers={"Authorization": f"Bearer {self.token}"}
                ) as client:
                    response = await client.get(f"{self.url}/v1/devices")
                    response.raise_for_status()
                    self.devices = response.json()
            self.query_one("#summary", Static).update(
                f"{'DEMO • SYNTHETIC • NO REAL DEVICES' if self.demo else 'LIVE • ENROLLED HOSTS'}   |   {len(self.devices)} devices   |   {sum(bool(d['alerts']) for d in self.devices)} need attention"
            )
            self.query_one("#status", Static).update(
                "Updated "
                + datetime.now().strftime("%H:%M:%S")
                + " • interface traffic includes LAN • unavailable sensors show reasons"
            )
            self.render_rows()
            if self.selected:
                await self.show_detail(self.selected)
        except (httpx.HTTPError, ValueError) as exc:
            self.query_one("#status", Static).update(
                f"Disconnected • retained view may be stale • {type(exc).__name__}"
            )

    def render_rows(self) -> None:
        table = self.query_one(DataTable)
        table.clear()
        visible: list[str] = []
        query = self.query_one(Input).value.lower()
        for device in self.devices:
            if query not in device["name"].lower():
                continue
            value = (
                (device.get("latest") or {})
                .get("readings", {})
                .get("cpu.utilization", {})
                .get("value")
            )
            visible.append(device["id"])
            table.add_row(
                device["name"],
                "REVOKED"
                if device["revoked"]
                else "STALE"
                if device["stale"]
                else "ONLINE",
                f"{value:.1f}%" if value is not None else "N/A",
                str(len(device["alerts"])),
                key=device["id"],
            )

        if not visible:
            self.selected = None
            self.query_one("#info", Static).update("No matching devices")
            self.query_one(Sparkline).data = []
        elif self.selected in visible:
            table.move_cursor(row=visible.index(self.selected))

    def on_input_changed(self, event: Input.Changed) -> None:
        self.render_rows()

    async def on_data_table_row_highlighted(
        self, event: DataTable.RowHighlighted
    ) -> None:
        if (
            event.cursor_row != event.data_table.cursor_row
            or not event.data_table.row_count
        ):
            return
        self.selected = str(event.row_key.value)
        await self.show_detail(self.selected)

    async def on_select_changed(self, event: Select.Changed) -> None:
        if self.selected:
            await self.show_detail(self.selected)

    async def show_detail(self, device_id: str) -> None:
        device = next((d for d in self.devices if d["id"] == device_id), None)
        if device is None:
            return
        sample = device.get("latest") or {}
        specs = sample.get("specs", {})
        subjects = [("Host • " + device["name"], "host")] + sorted(
            [
                ("VM • " + v + " • " + specs.get(k[:-4] + "state", "unknown"), k[:-4])
                for k, v in specs.items()
                if k.startswith("vm.") and k.endswith(".name")
            ]
        )
        chooser = self.query_one("#subject", Select)
        if subjects != self.subjects:
            self.subjects = subjects
            old = chooser.value
            with chooser.prevent(Select.Changed):
                chooser.set_options(subjects)
                chooser.value = old if old in dict(subjects).values() else "host"
        prefix = "" if chooser.value == "host" else str(chooser.value)
        if prefix != self.chart_prefix:
            self.query_one(Sparkline).data = []
            self.chart_prefix = prefix
            chart = self.query_one("#metric", Select)
            with chart.prevent(Select.Changed):
                chart.set_options(
                    [(label, prefix + key) for label, key in VM_METRICS]
                    if prefix
                    else HOST_METRICS
                )
                chart.value = prefix + "cpu" if prefix else "cpu.utilization"
        lines = [
            device["name"],
            f"Last contact: {device['last_contact']}",
            f"Sample captured: {sample.get('captured_at', 'unavailable')}",
            f"Uptime: {sample.get('uptime_s', 0) / 3600:.1f} h",
            "",
            "ALERTS: " + (" • ".join(device["alerts"]) or "None"),
            "",
            "HARDWARE",
        ]
        lines.extend(f"{k}: {v}" for k, v in specs.items() if not k.startswith("vm."))
        lines.append("\nREADINGS")
        for name, reading in sample.get("readings", {}).items():
            if name.startswith("vm."):
                continue
            value = reading["value"]
            lines.append(
                f"{name}: {value if value is not None else 'N/A'} {reading['unit']}"
                + (
                    f" — {reading.get('reason')}"
                    if value is None
                    else f" • {reading['kind']} • {reading['scope']}"
                )
            )
        lines.append("\nNETWORK • host interface traffic, includes LAN")
        for interface in sample.get("interfaces", []):
            rx, tx = interface["rx_bytes_s"], interface["tx_bytes_s"]
            lines.append(
                f"{interface['name']}: ↓ {round(rx) if rx is not None else 'N/A'} B/s ↑ {round(tx) if tx is not None else 'N/A'} B/s\nTotals RX {interface['rx_bytes']} / TX {interface['tx_bytes']} bytes\nLink {interface['speed_mbps'] or 'N/A'} Mbps • Wi-Fi signal {interface['wifi_signal_dbm'] if interface['wifi_signal_dbm'] is not None else 'N/A'} dBm • Wi-Fi link {interface['wifi_link_mbps'] or 'N/A'} Mbps\n{interface['details']}\n{interface.get('unavailable', {})}"
            )
        if prefix:
            lines = lines[:3] + [""] + vm_lines(sample, prefix)
        elif len(subjects) > 1:
            lines[6:6] = (
                ["VIRTUAL MACHINES"] + [label for label, _ in subjects[1:]] + [""]
            )
        self.query_one("#info", Static).update("\n".join(lines))
        metric = str(self.query_one("#metric", Select).value)
        try:
            history: list[dict[str, Any]]
            if self.demo:
                history = [
                    {
                        "readings": {
                            "cpu.utilization": {"value": 30 + 20 * math.sin(i / 5)}
                        }
                    }
                    for i in range(60)
                ]
            else:
                async with httpx.AsyncClient(
                    timeout=5, headers={"Authorization": f"Bearer {self.token}"}
                ) as client:
                    response = await client.get(
                        f"{self.url}/v1/devices/{device_id}/history"
                    )
                    response.raise_for_status()
                    history = response.json()
            if (
                self.selected != device_id
                or str(self.query_one("#metric", Select).value) != metric
            ):
                return
            values = []
            for point in history:
                if metric.startswith("network."):
                    key = "rx_bytes_s" if metric == "network.rx" else "tx_bytes_s"
                    rates = [
                        i[key]
                        for i in point.get("interfaces", [])
                        if i.get(key) is not None
                    ]
                    value = sum(rates) if rates else None
                else:
                    value = point["readings"].get(metric, {}).get("value")
                # Missing samples are omitted; do not substitute zero.
                if value is not None:
                    values.append(value)
            self.query_one(Sparkline).data = values
        except httpx.HTTPError:
            if (
                self.selected == device_id
                and str(self.query_one("#metric", Select).value) == metric
            ):
                self.query_one(Sparkline).data = []


def demo_devices() -> list[dict[str, Any]]:
    from homemon.shared.schema import Reading, Sample

    sample = Sample(
        boot_id="demo-only",
        uptime_s=12345,
        specs={"cpu": "SYNTHETIC demo CPU", "os": "Demo Linux"},
        readings={
            "cpu.utilization": Reading(value=42, unit="%", source="synthetic demo"),
            "power.wall": Reading(
                unit="W", source="none", reason="Not connected in demo", scope="wall"
            ),
        },
        interfaces=[],
    )
    return [
        {
            "id": "demo",
            "name": "Demo workstation",
            "revoked": False,
            "stale": False,
            "alerts": [],
            "last_contact": (datetime.now(UTC) - timedelta(seconds=2)).isoformat(),
            "latest": sample.model_dump(mode="json"),
        }
    ]
