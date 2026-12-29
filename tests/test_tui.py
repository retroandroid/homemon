from textual.widgets import DataTable, Input, Static

from homemon.tui.app import Dashboard


async def test_demo_smoke_and_search():
    app = Dashboard(demo=True)
    async with app.run_test(size=(140, 45)) as pilot:
        await pilot.pause()
        assert app.query_one(DataTable).row_count == 1
        assert "SYNTHETIC" in str(app.query_one("#summary", Static).content)
        app.query_one(Input).value = "missing device"
        await pilot.pause()
        assert app.query_one(DataTable).row_count == 0
        app.query_one(Input).value = "workstation"
        await pilot.pause()
        assert app.query_one(DataTable).row_count == 1
        await app.show_detail("demo")
        assert "Not connected in demo" in str(app.query_one("#info", Static).content)


async def test_keyboard_search_clears_unmatched_details_and_recovers():
    from textual.widgets import Sparkline

    app = Dashboard(demo=True)
    async with app.run_test(size=(100, 30)) as pilot:
        await pilot.pause()
        assert isinstance(app.focused, DataTable)
        await pilot.press("/", "z")
        await pilot.pause()
        assert app.selected is None
        assert "No matching" in str(app.query_one("#info", Static).content)
        assert not app.query_one(Sparkline).data
        await pilot.press("backspace", "enter")
        await pilot.pause()
        assert isinstance(app.focused, DataTable)
        assert app.selected == "demo"
        assert len(app.query_one(Sparkline).data) == 60


async def test_vm_selection_keeps_host_and_guest_metrics_separate(monkeypatch):
    from textual.widgets import Select

    from homemon.tui import app as ui

    devices = ui.demo_devices()
    prefix = "vm.01010101-0101-0101-0101-010101010101."
    devices[0]["latest"]["specs"].update(
        {prefix + "name": "Fixture guest", prefix + "state": "saved"}
    )
    monkeypatch.setattr(ui, "demo_devices", lambda: devices)
    app = Dashboard(demo=True)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        app.query_one("#subject", Select).value = prefix
        await pilot.pause()
        assert "Fixture guest • saved" in str(app.query_one("#info", Static).content)
        assert app.query_one("#metric", Select).value == prefix + "cpu"
        app.query_one("#subject", Select).value = "host"
        await pilot.pause()
        assert app.query_one("#metric", Select).value == "cpu.utilization"


async def test_compact_layout_shows_cards_and_chart_without_scrolling():
    app = Dashboard(demo=True)
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        assert app.has_class("compact")
        assert "42.0 %" in str(app.query_one("#card-0", Static).content)
        assert "60 samples" in str(app.query_one("#history-caption", Static).content)
        chart = app.query_one("#chart")
        assert chart.region.bottom <= app.query_one("#status").region.y
        await pilot.press("v")
        assert app.focused is app.query_one("#subject")
        await pilot.press("m")
        assert app.focused is app.query_one("#metric")
