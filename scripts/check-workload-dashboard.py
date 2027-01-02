"""Verify workload telemetry through the desktop reporter and real dashboard UI."""

import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

from playwright.sync_api import Page, expect, sync_playwright

from homemon.agent.native_host import NativeHost
from homemon.agent.workloads import WorkloadSettings


def check_workload(
    page: Page, name: str, cpu_unit: str, memory_label: str, memory_history: str
) -> float:
    page.get_by_text(name, exact=True).first.click()
    expect(page.locator("#host-title")).to_have_text(name)

    cpu = (
        page.locator(".metric-card")
        .filter(has_text="Processor")
        .locator(".metric-value")
    )
    ram = (
        page.locator(".metric-card")
        .filter(has=page.get_by_text(memory_label, exact=True))
        .locator(".metric-value")
    )
    expect(cpu).to_have_text(
        re.compile(rf"^[1-9][\d,.]*\s*{cpu_unit}$"), timeout=60_000
    )
    expect(ram).to_have_text(re.compile(r"^[1-9][\d,.]*\s+MiB$"), timeout=60_000)
    ram_text = ram.inner_text()
    print(f"{name}: {cpu.inner_text()} CPU, {ram_text} RAM", flush=True)

    history = page.locator("#chart-status")
    multiple = r"^(?:[2-9]|\d{2,}) samples · "
    expect(history).to_have_text(re.compile(multiple + r"CPU$"), timeout=45_000)
    page.locator("#metric").select_option(label=memory_history)
    expect(history).to_have_text(
        re.compile(multiple + re.escape(memory_history) + "$"), timeout=45_000
    )
    page.locator("#back").click()
    return float(ram_text.split()[0].replace(",", ""))


def main() -> None:
    settings = WorkloadSettings(
        docker="auto", kube_context="homemon-observer", kube_namespace="homemon-smoke"
    )
    stop = Event()
    with TemporaryDirectory(prefix="homemon-workload-dashboard-") as directory:
        host = NativeHost(Path(directory), Path("migrations").resolve())
        dashboard = host.start("", print)
        try:
            with ThreadPoolExecutor(max_workers=1) as executor:
                reporter = executor.submit(host.report, stop, print, settings)
                try:
                    with sync_playwright() as playwright:
                        browser = playwright.chromium.launch(channel="chrome")
                        page = browser.new_page(locale="en-US")
                        errors: list[str] = []
                        page.on("pageerror", lambda error: errors.append(str(error)))
                        page.goto(dashboard)
                        page.get_by_role("button", name="Main host", exact=True).click()
                        for prefix, cpu_unit, memory_label, memory_history in (
                            ("docker", "%", "Memory used", "Memory used"),
                            ("pod", "mCPU", "Memory", "Working set"),
                        ):
                            small = check_workload(
                                page,
                                f"{prefix}-small",
                                cpu_unit,
                                memory_label,
                                memory_history,
                            )
                            large = check_workload(
                                page,
                                f"{prefix}-large",
                                cpu_unit,
                                memory_label,
                                memory_history,
                            )
                            assert large - small >= 40, (prefix, small, large)
                        page.get_by_role("button", name="Find devices").click()
                        pairing = page.locator("#discovery")
                        expect(
                            pairing.get_by_role("button", name="Copy connection code")
                        ).to_be_visible()
                        pairing.get_by_role("button", name="Close", exact=True).click()
                        expect(pairing).not_to_be_visible()
                        assert not errors, errors
                        browser.close()
                finally:
                    stop.set()
                reporter.result(timeout=20)
        finally:
            host.stop()


if __name__ == "__main__":
    main()
