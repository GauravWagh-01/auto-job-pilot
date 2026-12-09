import json
from pathlib import Path

from starlette.requests import Request

from app.main import create_app


def _make_dummy_request(path: str = "/api/events") -> Request:
    scope = {
        "type": "http",
        "method": "GET",
        "path": path,
        "headers": [],
    }
    return Request(scope)


def test_sse_events_endpoint_and_service_broadcast(tmp_path: Path):
    app = create_app(data_dir=tmp_path, start_scheduler=False)
    service = app.state.service
    route_map = {r.path: r.endpoint for r in app.routes if hasattr(r, "endpoint")}
    assert "/api/events" in route_map

    # Verify subscription & emission mechanics on service
    q = service.subscribe_events()
    service.emit_event("job_step", {"title": "Backend Engineer", "step": "Filling Step 1"})
    service.emit_event("cycle_finish", {"cycle_in_progress": False})
    ev1 = q.get_nowait()
    ev2 = q.get_nowait()
    assert ev1["type"] == "job_step"
    assert ev1["step"] == "Filling Step 1"
    assert ev2["type"] == "cycle_finish"
    service.unsubscribe_events(q)

    # Verify SSE endpoint StreamingResponse snapshot frame with once=True
    resp = route_map["/api/events"](_make_dummy_request(), once=True)
    assert resp.media_type == "text/event-stream"

    async def _collect():
        chunks = []
        async for chunk in resp.body_iterator:
            chunks.append(chunk if isinstance(chunk, str) else chunk.decode("utf-8"))
        return "".join(chunks)

    import asyncio

    body = asyncio.run(_collect())
    assert "event: snapshot" in body
    data_line = next(line for line in body.splitlines() if line.startswith("data: "))
    payload = json.loads(data_line.removeprefix("data: "))
    assert payload["type"] == "snapshot"
    assert "cycle_in_progress" in payload
