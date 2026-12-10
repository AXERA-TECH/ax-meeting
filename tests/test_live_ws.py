from __future__ import annotations

import asyncio
import json
import ssl
import sys

import numpy as np
import soundfile as sf
import websockets


async def main() -> None:
    uri = sys.argv[1] if len(sys.argv) > 1 else "ws://127.0.0.1:8095/ws/meeting"
    path = sys.argv[2] if len(sys.argv) > 2 else "tests/data/meeting_2spk.wav"
    num_speakers = int(sys.argv[3]) if len(sys.argv) > 3 else 0
    audio, sr = sf.read(path, dtype="int16")
    assert sr == 16000, sr
    frame = 8000  # 0.5 s

    ssl_ctx = None
    if uri.startswith("wss://"):
        ssl_ctx = ssl.create_default_context()
        ssl_ctx.check_hostname = False
        ssl_ctx.verify_mode = ssl.CERT_NONE
    async with websockets.connect(uri, ssl=ssl_ctx, max_size=None, ping_interval=None) as ws:
        await ws.send(json.dumps({"type": "start", "sample_rate": 16000, "num_speakers": num_speakers}))
        ready = json.loads(await ws.recv())
        print("ready:", ready, flush=True)

        async def send_audio() -> None:
            for i in range(0, len(audio), frame):
                await ws.send(audio[i : i + frame].tobytes())
                await asyncio.sleep(0.5)
            await ws.send(json.dumps({"type": "stop"}))
            print("stop sent", flush=True)

        sender = asyncio.create_task(send_audio())
        done = False
        while not done:
            msg = json.loads(await ws.recv())
            t = msg.get("type")
            if t == "partial":
                seg = msg["segment"]
                print(f"partial [{seg['start']:.1f}-{seg['end']:.1f}] {seg['text'][:80]}", flush=True)
            elif t == "transcript":
                print("transcript:", len(msg["segments"]), "turns,", len(msg["speakers"]), "speakers", flush=True)
            elif t == "summary":
                print("summary chars:", len(msg.get("summary") or ""), flush=True)
            elif t == "done":
                result = msg.get("result") or {}
                print("done:", result.get("duration"), "s,", len(result.get("transcript", [])), "turns", flush=True)
                done = True
            elif t == "error":
                print("error:", msg, flush=True)
                done = True
            else:
                print("event:", t, flush=True)
        await sender


if __name__ == "__main__":
    asyncio.run(main())
