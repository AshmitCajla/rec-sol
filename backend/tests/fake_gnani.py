"""A local stand-in for Gnani's Vachana speech API, following the documented contract (docs.gnani.ai, read
2026-12-20). It checks requests the way the docs describe and answers with the documented response shapes.

It is a fake. Tests that use it prove the adapter matches the documentation, not that the live service behaves
the same way.
"""
import io
import json
import uuid
import wave
from email.parser import BytesParser
import httpx

STT_LANGUAGES = {"bn-IN", "en-IN", "gu-IN", "hi-IN", "kn-IN", "ml-IN", "mr-IN", "pa-IN", "ta-IN", "te-IN"}
TTS_RATES = {8000, 16000, 22050, 24000, 44100, 48000}
TTS_CONTAINERS = {"raw", "mp3", "wav", "mulaw", "alaw", "ogg"}


def make_wav(seconds: float, rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x01\x00" * int(seconds * rate))
    return buf.getvalue()


def _err(status: int, type_: str, message: str) -> httpx.Response:
    return httpx.Response(status, json={"success": False, "error": {"type": type_, "message": message}})


class FakeGnani:
    def __init__(self, key: str = "test-gnani-key"):
        self.key = key
        self.transcripts: list[str] = []  # returned in order, then "" (documented: empty is not an error)
        self.fail_next: list[int] = []    # HTTP statuses to return before succeeding
        self.stt_requests: list[dict] = []
        self.tts_requests: list[dict] = []

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.headers.get("X-API-Key-ID") != self.key:
            return httpx.Response(401, json={"success": False, "error": {"type": "INVALID_API_KEY", "message": "Invalid API key"}})
        if self.fail_next:
            status = self.fail_next.pop(0)
            if status == 429:
                return httpx.Response(429, json={"detail": {"error_code": "RATE_LIMITED", "status_code": 429,
                                                            "message": "Only 1 active request is allowed at a time."}})
            if status == 504:
                return httpx.Response(504, json={"error": "timeout", "code": "UPSTREAM_TIMEOUT", "message": "timed out"})
            return _err(status, {500: "INTERNAL_SERVER_ERROR", 503: "SERVICE_UNAVAILABLE"}.get(status, "ERROR"), "fake failure")
        if request.method == "POST" and request.url.path == "/stt/v3":
            return self._stt(request)
        if request.method == "POST" and request.url.path == "/api/v1/tts/inference":
            return self._tts(request)
        return httpx.Response(404, json={"detail": "Not Found"})

    def _stt(self, request: httpx.Request) -> httpx.Response:
        ctype = request.headers.get("content-type", "")
        if not ctype.startswith("multipart/form-data"):
            return _err(400, "INVALID_REQUEST", "multipart/form-data required")
        msg = BytesParser().parsebytes(b"Content-Type: " + ctype.encode() + b"\r\n\r\n" + request.content)
        fields, audio = {}, None
        for part in msg.get_payload():
            name = part.get_param("name", header="content-disposition")
            if name == "audio_file":
                audio = part.get_payload(decode=True)
            else:
                fields[name] = part.get_payload(decode=True).decode()
        if audio is None:
            return _err(400, "INVALID_REQUEST", "audio_file is required")
        if fields.get("language_code") not in STT_LANGUAGES:
            return _err(400, "INVALID_REQUEST", "language_code is invalid")
        try:
            with wave.open(io.BytesIO(audio)) as w:
                seconds = w.getnframes() / w.getframerate()
        except wave.Error:
            return _err(400, "INVALID_AUDIO", "unsupported audio")
        if seconds > 30:
            return _err(400, "MAX_AUDIO_DURATION_EXCEEDED", "Audio longer than 30 seconds")
        self.stt_requests.append({**fields, "seconds": round(seconds, 2)})
        text = self.transcripts.pop(0) if self.transcripts else ""
        return httpx.Response(200, json={
            "success": True, "request_id": str(uuid.uuid4()), "transcript": text,
            "model": fields.get("model", "prisma-v2.5"), "detected_language_code": "en-IN",
            "processing_time": 0.2, "end_to_end_latency": 0.3,
        })

    def _tts(self, request: httpx.Request) -> httpx.Response:
        try:
            body = json.loads(request.content)
        except ValueError:
            return httpx.Response(400, json={"success": False, "message": "Invalid JSON", "status_code": 400})
        cfg = body.get("audio_config") or {}
        problems = [
            not body.get("text"), len(body.get("text", "")) > 2048,
            body.get("model") not in {"timbre-v2.5", "timbre-v3.0"}, not body.get("voice"),
            cfg.get("sample_rate", 48000) not in TTS_RATES, cfg.get("container", "wav") not in TTS_CONTAINERS,
        ]
        if any(problems):
            return httpx.Response(400, json={"success": False, "message": "Invalid request", "status_code": 400})
        self.tts_requests.append(body)
        return httpx.Response(200, content=make_wav(0.5, cfg.get("sample_rate", 48000)),
                              headers={"content-type": "audio/wav"})
