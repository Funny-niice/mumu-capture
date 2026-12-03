"""mitmproxy addon that writes HTTP/HTTPS flows and WebSocket frames to JSONL."""
import base64
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path


def _capture_dir() -> Path:
    path = Path(os.environ.get("MUMU_CAPTURE_DIR", "."))
    path.mkdir(parents=True, exist_ok=True)
    return path


def _host_filters() -> list[str]:
    raw = os.environ.get("MUMU_HOST_FILTER", "")
    return [part.strip().lower() for part in raw.split(",") if part.strip()]


def _host_allowed(host: str, filters: list[str]) -> bool:
    if not filters:
        return True
    target = (host or "").lower()
    return any(f in target for f in filters)


def _encode_body(raw: bytes | None, limit: int) -> tuple[str, bool]:
    if not raw:
        return "", False
    truncated = len(raw) > limit
    chunk = raw[:limit]
    try:
        return chunk.decode("utf-8"), truncated
    except UnicodeDecodeError:
        return "base64:" + base64.b64encode(chunk).decode("ascii"), truncated


def _append_jsonl(filename: str, record: dict) -> None:
    target = _capture_dir() / filename
    with target.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        fh.flush()


class MuMuCaptureAddon:
    def response(self, flow) -> None:
        try:
            req = flow.request
            res = flow.response
            host = getattr(req, "pretty_host", "") or getattr(req, "host", "")
            if not _host_allowed(host, _host_filters()):
                return
            req_body, req_trunc = _encode_body(getattr(req, "raw_content", b""), 32768)
            res_body, res_trunc = _encode_body(getattr(res, "raw_content", b"") if res else b"", 65536)
            t_start = getattr(req, "timestamp_start", None)
            t_end = getattr(res, "timestamp_end", None) if res else None
            duration_ms = round((t_end - t_start) * 1000, 1) if (t_start and t_end) else None
            record = {
                "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                "method": getattr(req, "method", ""),
                "url": getattr(req, "pretty_url", ""),
                "host": host,
                "path": getattr(req, "path", ""),
                "status": getattr(res, "status_code", None) if res else None,
                "durationMs": duration_ms,
                "contentType": res.headers.get("content-type", "") if res else "",
                "reqHeaders": dict(req.headers) if getattr(req, "headers", None) else {},
                "reqBody": req_body,
                "reqTruncated": req_trunc,
                "resHeaders": dict(res.headers) if (res and getattr(res, "headers", None)) else {},
                "resBody": res_body,
                "resTruncated": res_trunc,
            }
            _append_jsonl("network.jsonl", record)
        except Exception:
            pass

    def websocket_message(self, flow) -> None:
        try:
            req = flow.request
            host = getattr(req, "pretty_host", "") or getattr(req, "host", "")
            if not _host_allowed(host, _host_filters()):
                return
            ws = getattr(flow, "websocket", None)
            if not ws or not ws.messages:
                return
            msg = ws.messages[-1]
            raw = msg.content if isinstance(msg.content, bytes) else str(msg.content).encode("utf-8", "replace")
            if getattr(msg, "is_text", False):
                payload, truncated = _encode_body(raw, 65536)
            else:
                truncated = len(raw) > 65536
                payload = "base64:" + base64.b64encode(raw[:65536]).decode("ascii")
            record = {
                "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                "url": getattr(req, "pretty_url", ""),
                "host": host,
                "direction": "C->S" if getattr(msg, "from_client", False) else "S->C",
                "isText": bool(getattr(msg, "is_text", False)),
                "size": len(raw),
                "truncated": truncated,
                "payload": payload,
            }
            _append_jsonl("websocket.jsonl", record)
        except Exception:
            pass


addons = [MuMuCaptureAddon()]
