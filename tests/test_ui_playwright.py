from __future__ import annotations

"""End-to-end browser test for the live meeting UI.

Uses Chromium's fake audio capture to feed a real meeting WAV into the page,
so the microphone path (getUserMedia -> AudioWorklet -> WebSocket) is
exercised without a physical microphone.
"""

import asyncio
import sys
from pathlib import Path

from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parent.parent
AUDIO = ROOT / "tests" / "data" / "meeting_2spk.wav"


async def main() -> None:
    base = sys.argv[1] if len(sys.argv) > 1 else "https://127.0.0.1:8096/"
    headless = "--headed" not in sys.argv
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=headless,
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
            accept_downloads=True,
        )
        page = await context.new_page()
        errors: list[str] = []
        page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
        page.on("pageerror", lambda exc: errors.append(str(exc)))

        await page.goto(base, wait_until="networkidle")
        await page.wait_for_selector("#startLiveBtn")
        print("title:", await page.title())

        await page.click("#startLiveBtn")
        await page.wait_for_function(
            "() => document.querySelectorAll('#subtitleLines .subtitle-line').length > 0",
            timeout=30000,
        )
        lines = await page.locator("#subtitleLines .subtitle-line").count()
        print("live subtitle lines:", lines)
        print("live status:", await page.locator("#liveStatus").inner_text())
        await page.screenshot(path=str(ROOT / "tests" / "ui_live.png"), full_page=True)

        # Let a rolling MOSS update and a summary tick happen.
        await page.wait_for_timeout(22000)
        transcript_meta = await page.locator("#transcriptMeta").inner_text()
        print("transcript meta:", transcript_meta)
        await page.screenshot(path=str(ROOT / "tests" / "ui_live_22s.png"), full_page=True)

        await page.click("#stopLiveBtn")
        await page.wait_for_function(
            "() => lastResult && !document.getElementById('exportSrtBtn').disabled",
            timeout=60000,
        )
        print("done, summary chars:", len(await page.locator("#summaryBody").inner_text()))

        async with page.expect_download() as download_info:
            await page.click("#exportSrtBtn")
        download = await download_info.value
        target = ROOT / "tests" / "ui_export.srt"
        await download.save_as(str(target))
        print("srt bytes:", target.stat().st_size)

        # Tabs
        await page.click("#tabDevice")
        await page.wait_for_timeout(1500)
        print("device cards:", await page.locator("#deviceGrid .metric-card").count())
        await page.click("#tabHistory")
        await page.wait_for_timeout(1000)
        print("history items:", await page.locator("#historyList .history-item").count())
        await page.screenshot(path=str(ROOT / "tests" / "ui_history.png"), full_page=True)

        print("console errors:", errors[:10])
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
