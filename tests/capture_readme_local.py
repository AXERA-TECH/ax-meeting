from __future__ import annotations

"""Build README screenshots without requiring model services.

Uses the static web UI plus real history data, and the still-running tempmon
agent for the device tab.  Live/history screenshots come from the earlier
Playwright run.
"""

import asyncio
import json
import os
import shutil
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import requests
from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
OUT = ROOT / "docs" / "images"
OUT.mkdir(parents=True, exist_ok=True)


def serve() -> ThreadingHTTPServer:
    handler = lambda *args, **kwargs: SimpleHTTPRequestHandler(*args, directory=str(WEB), **kwargs)
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


async def main() -> None:
    server = serve()
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}/"

    history_path = ROOT / "data" / "history" / "eee475f554744a56990c3afc499ba8d1.json"
    history = json.loads(history_path.read_text(encoding="utf-8"))
    try:
        device_base = os.environ.get("AX_DEVICE_BASE", "http://127.0.0.1:8080")
        device = requests.get(f"{device_base}/api/stats", timeout=5).json()
    except Exception:
        device = {}

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(
            viewport={"width": 1440, "height": 960}, device_scale_factor=1
        )
        page = await context.new_page()
        await page.goto(base, wait_until="networkidle")
        await page.wait_for_selector("#tabSummary")

        await page.evaluate(
            """(data) => {
              asrChip.classList.add('on');
              llmChip.classList.add('on');
              statusText.textContent = '服务就绪';
              lastResult = {
                filename: data.filename,
                duration: data.duration,
                speakers: data.speakers || [],
                transcript: data.transcript || [],
                summary: data.summary || '',
                timings: data.timings || {},
                warnings: data.warnings || [],
              };
              lastSummary = data.summary || '';
              lastSummaryResult = lastResult;
              renderTranscript(lastResult.transcript, lastResult.duration, true);
              renderMeta(lastResult);
              summaryBadge.hidden = false;
              enableSummary('demo');
              switchTab('transcript');
            }""",
            history,
        )
        await page.wait_for_timeout(400)
        await page.screenshot(path=str(OUT / "overview.png"))
        print("overview.png", await page.locator("#transcriptMeta").inner_text())

        await page.evaluate(
            """() => {
              switchTab('summary');
              renderSummaryView();
            }"""
        )
        await page.wait_for_timeout(400)
        await page.screenshot(path=str(OUT / "summary.png"))
        print("summary.png", len(await page.locator("#summaryBody").inner_text()))

        await page.evaluate(
            """(data) => {
              deviceData = data;
              switchTab('device');
              renderDevice();
            }""",
            device,
        )
        await page.wait_for_timeout(400)
        await page.screenshot(path=str(OUT / "device.png"))
        print("device.png", await page.locator("#deviceGrid .metric-card").count())

        await browser.close()
    server.shutdown()

    # Real screenshots captured against the board earlier.
    for src, dst in [
        (ROOT / "tests" / "ui_live_22s.png", OUT / "live.png"),
        (ROOT / "tests" / "ui_history.png", OUT / "history.png"),
    ]:
        if src.exists():
            shutil.copyfile(src, dst)
            print(dst.name)


if __name__ == "__main__":
    asyncio.run(main())
