import math
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from rich.text import Text
from textual import work
from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.events import Resize
from textual.widgets import (
    DataTable,
    Footer,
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


def format_number(value: float | None, unit: str) -> str:
    if value is None:
        return "Unavailable"
    if unit == "B/s":
        if value >= 1024**2:
            return f"{value / 1024**2:,.1f} MiB/s"
        if value >= 1024:
            return f"{value / 1024:,.1f} KiB/s"
    if unit == "MiB" and value >= 1024:
        return f"{value / 1024:,.1f} GiB"
    return f"{value:,.1f} {unit}"


def metric_cards(sample: dict[str, Any], prefix: str) -> list[tuple[str, str]]:
    readings = sample.get("readings", {})

    def reading(key: str) -> str:
        item = readings.get(key, {})
        return format_number(item.get("value"), item.get("unit", ""))

    if prefix:
        return [
            ("CPU  /  HOST CORE", reading(prefix + "cpu")),
            ("RESIDENT RAM", reading(prefix + "rss")),
            (
                "DISK  /  READ · WRITE",
                f"{reading(prefix + 'read')} · {reading(prefix + 'write')}",
            ),
            (
                "NETWORK  /  RX · TX",
                f"{reading(prefix + 'rx')} · {reading(prefix + 'tx')}",
            ),
        ]
    totals = []
    for key in ("rx_bytes_s", "tx_bytes_s"):
        known = [i[key] for i in sample.get("interfaces", []) if i.get(key) is not None]
        totals.append(format_number(sum(known) if known else None, "B/s"))
    return [
        ("CPU UTILIZATION", reading("cpu.utilization")),
        ("MEMORY UTILIZATION", reading("memory.utilization")),
        ("ROOT DISK USED", reading("storage.root.utilization")),
        ("NETWORK  /  RX · TX", " · ".join(totals)),
    ]


def vm_lines(sample: dict[str, Any], prefix: str) -> list[str]:
    specs = sample["specs"]
    lines = [
        f"{specs[prefix + 'name']} • {specs.get(prefix + 'state', 'unknown')}",
        specs.get(prefix + "os", ""),
        "",
        "ALLOCATION",
    ]
    for name, key in [
        ("Assigned CPUs", "vcpus"),
        ("Assigned RAM", "ram"),
        ("Video RAM", "vram"),
        ("Disk capacity", "capacity"),
        ("Image size on host", "allocated"),
        *VM_METRICS[:-1],
    ]:
        if key == "cpu":
            lines.extend(["", "LIVE RESOURCE DETAILS"])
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
        "NETWORK ADAPTERS",
        specs.get(prefix + "adapters", "Unavailable"),
        "",
        "CPU 100% = one host core. Resident RAM includes VM process overhead.",
        "Image size covers attached images only.",
        f"VM UUID: {prefix[3:-1]}",
    ]


class Dashboard(App[None]):
    AUTO_FOCUS = "#devices"
    TITLE = "HomeMon"
    CSS = """
    Screen { background: #0b1017; color: #e3ebf5; }
    #masthead { height: 3; padding: 1 2; background: #152131; }
    #brand { width: 20; color: #64e6be; text-style: bold; }
    #summary { width: 1fr; color: #aabbd0; content-align: right middle; }
    #body { height: 1fr; }
    #sidebar { width: 30%; min-width: 22; max-width: 37; height: 1fr; background: #111a26; padding: 0 1; }
    #device-label { height: 2; padding: 1 1 0 1; color: #9fbbd5; text-style: bold; }
    #search { height: 3; margin-bottom: 1; background: #0b131d; border: round #2c435b; }
    #search:focus { border: round #64e6be; }
    DataTable { height: 1fr; background: #111a26; color: #e3ebf5; }
    DataTable > .datatable--header { background: #18283a; color: #9fbbd5; }
    DataTable > .datatable--cursor { background: #224437; color: #d6ffee; }
    #main { width: 1fr; height: 1fr; padding: 0 1; }
    #title { height: 2; padding: 1 1 0 1; text-style: bold; color: #f1f7ff; }
    #controls { height: 3; margin-bottom: 1; }
    #subject { width: 3fr; }
    #metric { width: 2fr; margin-left: 1; }
    Select { background: #111c29; }
    #cards { height: 5; layout: grid; grid-size: 4 1; grid-gutter: 0 1; margin-bottom: 1; }
    .metric { height: 100%; border-top: solid #386952; padding: 0 1; background: #142331; }
    #chart { height: 6; padding: 0 1; background: #111c29; margin-bottom: 1; }
    #history-caption { height: 1; color: #9fbbd5; }
    Sparkline { height: 4; color: #64e6be; }
    #detail { height: 1fr; min-height: 2; padding: 0 1; background: #111a26; }
    #info { height: auto; }
    #status { height: 1; padding: 0 2; color: #aabbd0; background: #152131; }
    Footer { background: #111a26; }
    .compact #sidebar { width: 22; }
    .compact #brand { width: 11; }
    .compact #summary { content-align: left middle; }
    .compact #cards { grid-size: 2 2; height: 6; }
    .compact .metric { border-top: none; }
    .compact #chart { height: 4; }
    .compact Sparkline { height: 3; }
    .small #body { layout: vertical; }
    .small #sidebar { width: 100%; max-width: 100%; height: 7; }
    .small #search { margin-bottom: 0; }
    .small #main { width: 100%; height: 1fr; }
    .small #cards { margin-bottom: 0; }
    """
    BINDINGS = [
        ("q", "quit", "Quit"),
        ("r", "refresh", "Refresh"),
        ("/", "search", "Search"),
        ("v", "view", "Host / VM"),
        ("m", "metric", "Metric"),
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
        with Horizontal(id="masthead"):
            yield Static("HOMEMON", id="brand")
            yield Static("Connecting…", id="summary", markup=False)
        with Horizontal(id="body"):
            with Vertical(id="sidebar"):
                yield Static("DEVICES", id="device-label")
                yield Input(placeholder="Find a device", id="search")
                yield DataTable(id="devices", cursor_type="row")
            with Vertical(id="main"):
                yield Static("Select a device", id="title", markup=False)
                with Horizontal(id="controls"):
                    yield Select(
                        [("Host", "host")],
                        value="host",
                        allow_blank=False,
                        id="subject",
                    )
                    yield Select(
                        HOST_METRICS,
                        value="cpu.utilization",
                        allow_blank=False,
                        id="metric",
                    )
                with Vertical(id="cards"):
                    for index in range(4):
                        yield Static(
                            "", id=f"card-{index}", classes="metric", markup=False
                        )
                with Vertical(id="chart"):
                    yield Static("HISTORY", id="history-caption", markup=False)
                    yield Sparkline([], id="history")
                with VerticalScroll(id="detail"):
                    yield Static("Select a device", id="info", markup=False)
        yield Static("", id="status", markup=False)
        yield Footer()

    def on_resize(self, event: Resize) -> None:
        self.set_class(event.size.width < 102, "compact")
        self.set_class(event.size.width < 66, "small")

    def action_view(self) -> None:
        self.query_one("#subject", Select).focus()

    def action_metric(self) -> None:
        self.query_one("#metric", Select).focus()

    def on_mount(self) -> None:
        self.query_one(DataTable).add_columns("Device", "State")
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
                + "   /   Refreshes every 5 s"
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
            visible.append(device["id"])
            table.add_row(
                device["name"],
                Text(
                    "REVOKED"
                    if device["revoked"]
                    else "STALE"
                    if device["stale"]
                    else "ONLINE",
                    style="#fb916e"
                    if device["revoked"] or device["stale"]
                    else "#64e6be",
                ),
                key=device["id"],
            )

        if not visible:
            self.selected = None
            self.query_one("#info", Static).update("No matching devices")
            self.query_one("#title", Static).update("No device selected")
            self.query_one("#history-caption", Static).update("HISTORY")
            for index in range(4):
                self.query_one(f"#card-{index}", Static).update("")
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
        title = specs.get(prefix + "name", device["name"]) if prefix else device["name"]
        state = (
            specs.get(prefix + "state", "Unknown")
            if prefix
            else (
                "Revoked"
                if device["revoked"]
                else "Stale"
                if device["stale"]
                else "Online"
            )
        )
        self.query_one("#title", Static).update(f"{title}   /   {state}")
        for index, (label, display) in enumerate(metric_cards(sample, prefix)):
            card = Text(label + "\n", style="bold #9fbbd5")
            card.append(
                display, style="bold #eaf5ff" if display != "Unavailable" else "#9fbbd5"
            )
            self.query_one(f"#card-{index}", Static).update(card)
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
            lines = vm_lines(sample, prefix)
            lines.extend(
                [
                    "",
                    f"Host: {device['name']}",
                    f"Sample: {sample.get('captured_at', 'unavailable')}",
                ]
            )
        elif len(subjects) > 1:
            lines[6:6] = (
                ["VIRTUAL MACHINES"] + [label for label, _ in subjects[1:]] + [""]
            )
        detail = Text()
        for line in lines:
            heading = line.isupper() or line.startswith(("NETWORK ", "ALERTS:"))
            detail.append(line + "\n", style="bold #88c9ee" if heading else None)
        self.query_one("#info", Static).update(detail)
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
            self.query_one("#history-caption", Static).update(
                f"HISTORY   /   {len(values)} samples"
                if values
                else "HISTORY   /   No readings for this metric"
            )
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
