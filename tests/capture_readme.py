from __future__ import annotations

"""Capture README screenshots from the board deployment."""

import asyncio
import sys
from pathlib import Path

from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "images"
OUT.mkdir(parents=True, exist_ok=True)
AUDIO = ROOT / "tests" / "data" / "meeting_2spk.wav"


async def main() -> None:
    base = sys.argv[1] if len(sys.argv) > 1 else "https://127.0.0.1:8096/"
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=True,
            args=[
                "--use-fake-ui-for-media-stream",
                "--use-fake-device-for-media-stream",
                f"--use-file-for-fake-audio-capture={AUDIO}",
                "--autoplay-policy=no-user-gesture-required",
            ],
        )
        context = await browser.new_context(
            ignore_https_errors=True,
            viewport={"width": 1440, "height": 960},
            device_scale_factor=1,
        )
        page = await context.new_page()
        errors: list[str] = []
        page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
        page.on("pageerror", lambda exc: errors.append(str(exc)))

        await page.goto(base, wait_until="networkidle")
        await page.wait_for_selector("#startLiveBtn")

        # Batch demo: 34s / 2 speakers, server-side sample job.
        await page.click("[data-sample='/samples/meeting_2spk.wav']")
        await page.wait_for_function(
            "() => document.getElementById('progressText').textContent.includes('完成')",
            timeout=60000,
        )
        await page.wait_for_timeout(600)
        await page.screenshot(path=str(OUT / "overview.png"))
        print("overview.png")

        await page.click("#tabSummary")
        await page.wait_for_timeout(800)
        await page.screenshot(path=str(OUT / "summary.png"))
        print("summary.png")

        await page.click("#tabDevice")
        await page.wait_for_timeout(1600)
        await page.screenshot(path=str(OUT / "device.png"))
        print("device.png")

        await page.click("#tabHistory")
        await page.wait_for_timeout(900)
        await page.screenshot(path=str(OUT / "history.png"))
        print("history.png")

        # Live meeting demo with the fake microphone.
        await page.click("#tabTranscript")
        await page.click("#startLiveBtn")
        await page.wait_for_function(
            "() => document.querySelectorAll('#subtitleLines .subtitle-line').length >= 2",
            timeout=30000,
        )
        await page.wait_for_timeout(1500)
        await page.screenshot(path=str(OUT / "live.png"))
        print("live.png")

        await page.click("#stopLiveBtn")
        await page.wait_for_function(
            "() => lastResult && !document.getElementById('exportSrtBtn').disabled",
            timeout=60000,
        )
        print("console errors:", errors[:10])
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
