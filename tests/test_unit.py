from __future__ import annotations

import asyncio
import json
import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient

from app.align import align_segments, merge_turns
from app.asr import ASRSegment
from app.audio import iter_chunks, load_audio, probe_audio_duration
from app.diarization import SpeakerSegment
from app.jobs import JobManager
from app.moss import MossClient, MossSegment
from app.pipeline import MeetingPipeline
from app.streaming import AudioBuffer, LiveSession
from app.subtitles import build_srt, srt_timestamp
from app.summary import QwenLLMClient, _split_text, format_transcript


class TestSubtitlesAndAlign(unittest.TestCase):
    def test_srt_timestamp_and_build(self):
        self.assertEqual(srt_timestamp(0), "00:00:00,000")
        self.assertEqual(srt_timestamp(3661.25), "01:01:01,250")
        srt = build_srt([
            {"start": 0.5, "end": 2.0, "speaker": "S01", "text": "你好"},
            {"start": 2.0, "end": 2.0, "speaker": "S02", "text": "测试"},
            {"start": 5.0, "end": 6.0, "speaker": "S01", "text": "   "},
        ])
        self.assertIn("1\n00:00:00,500 --> 00:00:02,000\nS01: 你好", srt)
        self.assertIn("2\n00:00:02,000 --> 00:00:05,000\nS02: 测试", srt)
        self.assertNotIn("3\n", srt)

    def test_align_and_merge_turns(self):
        asr = [
            ASRSegment(0.0, 2.0, "第一句"),
            ASRSegment(2.2, 4.0, "第二句"),
            ASRSegment(5.0, 6.0, "间隙句"),
        ]
        spk = [
            SpeakerSegment(0.0, 4.1, "SPEAKER_00"),
            SpeakerSegment(6.5, 9.0, "SPEAKER_01"),
        ]
        aligned = align_segments(asr, spk)
        self.assertEqual([a["speaker"] for a in aligned], ["SPEAKER_00", "SPEAKER_00", "SPEAKER_01"])
        merged = merge_turns(aligned, max_gap=0.5)
        self.assertEqual(len(merged), 2)
        self.assertEqual(merged[0]["text"], "第一句 第二句")
        self.assertEqual(merged[0]["end"], 4.0)


class TestSummary(unittest.TestCase):
    def test_format_transcript_missing_speaker_no_keyerror(self):
        # Regression test: live rolling summary may fall back to asr_segments without speaker key.
        text = format_transcript([
            {"start": 1.0, "end": 3.0, "text": "未分配说话人"},
            {"start": 5.0, "end": 7.0, "speaker": "S01", "text": "已分配说话人"},
        ])
        self.assertIn("[00:01] ASR: 未分配说话人", text)
        self.assertIn("[00:05] S01: 已分配说话人", text)

    def test_split_text_long_line(self):
        chunks = _split_text("a" * 250, 100)
        self.assertEqual([len(c) for c in chunks], [100, 100, 50])

    def test_summarize_recursive_reduce(self):
        client = QwenLLMClient(base_url="http://127.0.0.1:1")
        calls = []

        def fake_chat(prompt: str, max_tokens: int = 1024) -> str:
            calls.append((len(prompt), max_tokens))
            return "要点：" + ("x" * 60)

        client._chat = fake_chat
        transcript = [
            {"start": i * 2.0, "end": i * 2.0 + 1.5, "speaker": "S01", "text": "内容" * 30}
            for i in range(6)
        ]
        result = client.summarize(transcript, max_chars=120)
        self.assertTrue(result.startswith("要点："))
        self.assertGreater(len(calls), 2)
        # Final merge uses expanded token budget.
        self.assertEqual(calls[-1][1], 2048)


class TestMossClient(unittest.TestCase):
    def test_parse_segments_and_fallback(self):
        segs = MossClient.parse("[0.29][S01]你好[2.10][2.15][S02]世界[4.00]")
        self.assertEqual(len(segs), 2)
        self.assertEqual((segs[0].start, segs[0].end, segs[0].speaker, segs[0].text), (0.29, 2.10, "S01", "你好"))
        self.assertEqual((segs[1].start, segs[1].end, segs[1].speaker, segs[1].text), (2.15, 4.00, "S02", "世界"))

        plain = MossClient.parse("纯文本输出")
        self.assertEqual(len(plain), 1)
        self.assertEqual(plain[0].speaker, "S01")
        self.assertEqual(plain[0].text, "纯文本输出")

    def test_available_ttl_recovers(self):
        client = MossClient(base_url="http://127.0.0.1:1", health_ttl=0.05)
        fake_session = MagicMock()
        fake_session.get.side_effect = [
            RuntimeError("down"),
            MagicMock(status_code=200),
        ]
        client._get_session = lambda: fake_session
        self.assertFalse(client.available())
        # Still cached as False immediately.
        self.assertFalse(client.available())
        # Force refresh recovers.
        self.assertTrue(client.available(force=True))

    def test_match_segments_with_audio_offset_and_sampling(self):
        encoder = MagicMock()
        encoder.embed.side_effect = lambda wavs: np.tile(np.array([[1.0, 0.0]]), (len(wavs), 1))
        client = MossClient(base_url="http://127.0.0.1:1", speaker_encoder=encoder)
        sr = 16000
        # 20s window starting at offset 100s
        window_audio = np.ones(20 * sr, dtype=np.float32) * 0.1
        segs = [
            MossSegment(100.0 + i * 2.0, 100.0 + i * 2.0 + 1.5, "S01", f"turn {i}")
            for i in range(8)
        ]
        matched, centroids, labels = client.match_segments(
            segs, window_audio, sr, [], [], audio_offset=100.0
        )
        # Should sample at most moss_speaker_match_samples (5) instead of all 8.
        self.assertLessEqual(len(encoder.embed.call_args[0][0]), 5)
        self.assertEqual(labels, ["S01"])
        self.assertTrue(all(s.speaker == "S01" for s in matched))

    def test_plan_chunks_uses_silence_split(self):
        encoder = MagicMock()
        encoder.find_silence_split.return_value = 465.0
        client = MossClient(base_url="http://127.0.0.1:1", speaker_encoder=encoder)
        sr = 16000
        audio = np.zeros(600 * sr, dtype=np.float32)
        bounds = client._plan_chunks(audio, sr)
        self.assertEqual(bounds[0], (0, 465 * sr))
        self.assertEqual(bounds[1], (465 * sr, 600 * sr))


class TestPipelineFallback(unittest.TestCase):
    def test_moss_failure_falls_back_to_asr_campp(self):
        sr = 16000
        audio = np.zeros(sr * 2, dtype=np.float32)
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
            sf.write(f.name, audio, sr)
            wav_path = f.name
        try:
            pipe = MeetingPipeline()
            pipe.moss.available = MagicMock(return_value=True)
            pipe.moss.transcribe_audio = MagicMock(side_effect=RuntimeError("moss 500"))
            pipe.asr.transcribe = MagicMock(return_value=[ASRSegment(0.0, 2.0, "回退文本")])
            pipe.diarizer.diarize = MagicMock(return_value=[SpeakerSegment(0.0, 2.0, "SPEAKER_00")])
            pipe.llm.summarize = MagicMock(return_value="## 会议摘要\n- OK")

            res = pipe.process(wav_path, num_speakers=1)
            self.assertEqual(len(res["transcript"]), 1)
            self.assertEqual(res["transcript"][0]["text"], "回退文本")
            self.assertTrue(any("MOSS 转写失败" in w for w in res["warnings"]))
        finally:
            if os.path.exists(wav_path):
                os.remove(wav_path)


class TestStreamingAndBuffer(unittest.TestCase):
    def test_audio_buffer_max_seconds(self):
        buf = AudioBuffer(sr=16000, initial_seconds=1.0, max_seconds=2.0)
        w1 = buf.append(np.ones(16000, dtype=np.float32))
        w2 = buf.append(np.ones(24000, dtype=np.float32))
        w3 = buf.append(np.ones(8000, dtype=np.float32))
        self.assertEqual(w1, 16000)
        self.assertEqual(w2, 16000)
        self.assertEqual(w3, 0)
        self.assertTrue(buf.truncated)
        self.assertAlmostEqual(buf.duration, 2.0)

    def test_live_session_snapshot_and_nonblocking_stop(self):
        events = []

        async def send(payload):
            events.append(payload)

        asr = MagicMock()
        asr.transcribe_chunk.return_value = "测试字幕"
        diarizer = MagicMock()
        diarizer.speech_stats.return_value = (0.8, 1.6)
        diarizer.diarize.return_value = [SpeakerSegment(0.0, 2.0, "SPEAKER_00")]
        llm = MagicMock()
        llm.summarize.return_value = "## 会议摘要\n- 测试"
        moss = MagicMock()
        moss.available.return_value = False

        async def run():
            session = LiveSession(asr=asr, diarizer=diarizer, llm=llm, send=send, moss=moss)
            pcm = (np.ones(16000 * 2, dtype=np.int16) * 2000).tobytes()
            await session.add_audio(pcm)
            snap = session.snapshot_result()
            self.assertIsNotNone(snap)
            self.assertEqual(snap["transcript"][0]["text"], "测试字幕")
            await session.stop()
            self.assertIsNotNone(session.result)
            self.assertEqual(session.result["summary"], "## 会议摘要\n- 测试")

        asyncio.run(run())
        self.assertTrue(any(e.get("type") == "partial" for e in events))
        self.assertTrue(any(e.get("type") == "done" for e in events))


class TestAudioAndApi(unittest.TestCase):
    def test_audio_probe_and_load(self):
        sr = 16000
        audio = np.linspace(-0.5, 0.5, sr, dtype=np.float32)
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
            sf.write(f.name, audio, sr)
            path = f.name
        try:
            self.assertAlmostEqual(probe_audio_duration(path), 1.0, places=2)
            loaded, out_sr = load_audio(path, target_sr=16000)
            self.assertEqual(out_sr, 16000)
            self.assertEqual(len(loaded), sr)
            chunks = list(iter_chunks(loaded, sr, chunk_seconds=0.5))
            self.assertEqual(len(chunks), 2)
        finally:
            if os.path.exists(path):
                os.remove(path)

    def test_samples_whitelist_and_history_delete_and_health(self):
        import app.main as main_mod

        with patch.object(main_mod.manager, "warmup"):
            client = TestClient(main_mod.app)
            # Path traversal / non-whitelisted file rejected.
            resp = client.get("/samples/silence.wav")
            self.assertEqual(resp.status_code, 404)
            resp = client.get("/samples/..%2F..%2FREADME.md")
            self.assertEqual(resp.status_code, 404)

            # Health includes moss fields.
            with patch.object(main_mod, "_check_model", return_value=True), \
                 patch.object(main_mod.manager.pipeline.moss, "available", return_value=True):
                main_mod._health_cache["time"] = 0.0
                health_resp = client.get("/api/health")
                self.assertEqual(health_resp.status_code, 200)
                body = health_resp.json()
                self.assertIn("moss", body)
                self.assertIn("use_moss", body)
                self.assertTrue(body["moss"])

            # History save and delete round-trip.
            hid = main_mod.manager.save_live_history(
                {"duration": 1.0, "speakers": ["S01"], "transcript": [], "summary": "ok"},
                filename="unit-test",
            )
            self.assertIsNotNone(hid)
            del_resp = client.delete(f"/api/history/{hid}")
            self.assertEqual(del_resp.status_code, 200)
            self.assertEqual(client.get(f"/api/history/{hid}").status_code, 404)

            # /api/config exposes version matching VERSION file.
            cfg_resp = client.get("/api/config")
            self.assertEqual(cfg_resp.status_code, 200)
            self.assertEqual(cfg_resp.json()["version"], main_mod.__version__)

            # Unsupported upload extension returns 400.
            bad_upload = client.post(
                "/api/meetings",
                files={"file": ("notes.txt", b"not audio", "text/plain")},
                data={"num_speakers": "2"},
            )
            self.assertEqual(bad_upload.status_code, 400)

    def test_ws_control_param_validation_and_duplicate_start(self):
        import app.main as main_mod

        self.assertEqual(main_mod._parse_ws_sample_rate(16000), 16000)
        self.assertEqual(main_mod._parse_ws_sample_rate(48000), 48000)
        self.assertEqual(main_mod._parse_ws_sample_rate(0), 16000)
        self.assertEqual(main_mod._parse_ws_sample_rate(-1), 16000)
        self.assertEqual(main_mod._parse_ws_sample_rate(9999999), 16000)
        self.assertEqual(main_mod._parse_ws_sample_rate("bad"), 16000)

        self.assertIsNone(main_mod._parse_ws_num_speakers(None))
        self.assertIsNone(main_mod._parse_ws_num_speakers(0))
        self.assertIsNone(main_mod._parse_ws_num_speakers("bad"))
        self.assertEqual(main_mod._parse_ws_num_speakers(3), 3)
        self.assertEqual(main_mod._parse_ws_num_speakers(99), 20)

        with patch.object(main_mod.manager, "warmup"), \
             patch.object(main_mod.manager.pipeline.llm, "summarize", return_value="没有可总结的转写内容。"), \
             patch.object(main_mod.manager, "save_live_history", return_value=None):
            client = TestClient(main_mod.app)
            with client.websocket_connect("/ws/meeting") as ws:
                ws.send_json({"type": "start", "sample_rate": "bad", "num_speakers": 0})
                self.assertEqual(ws.receive_json(), {"type": "ready"})
                # Duplicate start should cleanly replace session without error.
                ws.send_json({"type": "start", "sample_rate": 16000, "num_speakers": 2})
                self.assertEqual(ws.receive_json(), {"type": "ready"})
                ws.send_json({"type": "stop"})
                ev1 = ws.receive_json()
                ev2 = ws.receive_json()
                self.assertEqual(ev1["type"], "summary")
                self.assertEqual(ev2["type"], "done")

    def test_campplus_fallback_when_weights_missing(self):
        from app.diarization import SpeakerDiarizer

        diar = SpeakerDiarizer()
        captured = {}

        def fake_pipeline(task, model):
            captured["task"] = task
            captured["model"] = model
            return MagicMock()

        fake_ms = MagicMock()
        fake_ms.pipeline = fake_pipeline
        with patch.dict("sys.modules", {"modelscope": MagicMock(), "modelscope.pipelines": fake_ms}), \
             patch("app.diarization.os.path.isfile", side_effect=lambda p: p.endswith("configuration.json")):
            diar._get_pipeline()
        # configuration.json alone without campplus_cn_common.bin must fall back to ModelScope ID.
        self.assertEqual(captured["model"], "iic/speech_campplus_sv_zh-cn_16k-common")

    def test_job_cleanup_temp_upload(self):
        sr = 16000
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
            sf.write(f.name, np.zeros(sr, dtype=np.float32), sr)
            tmp_path = f.name
        jm = JobManager(max_workers=1)
        jm.pipeline.process = MagicMock(return_value={
            "duration": 1.0,
            "speakers": ["S01"],
            "transcript": [{"start": 0.0, "end": 1.0, "speaker": "S01", "text": "ok"}],
            "summary": "ok",
            "warnings": [],
            "timings": {"total": 0.1, "summary": 0.05},
        })
        jm._save_history = MagicMock()
        jm._run("job123", tmp_path, 1, cleanup_audio=True)
        self.assertFalse(os.path.exists(tmp_path))


if __name__ == "__main__":
    unittest.main()
