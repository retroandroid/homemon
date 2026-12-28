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
