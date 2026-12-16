"""
Interactive pseudo-terminal (PTY) WebSocket endpoint (/ws/terminal).
"""
import asyncio
import json
import os

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from auth import extract_token_from_websocket, is_auth_enabled, verify_token

router = APIRouter()


@router.websocket("/ws/terminal")
async def terminal_websocket(websocket: WebSocket):
    """Real interactive shell over WebSocket, backed by a pseudo-terminal (PTY)."""
    if is_auth_enabled() and not verify_token(extract_token_from_websocket(websocket)):
        await websocket.close(code=4401)
        return
    await websocket.accept()

    try:
        from terminal.pty_session import PtySession
    except ImportError:
        await websocket.send_json(
            {"type": "error", "message": "Interactive terminal is not supported on this platform"}
        )
        await websocket.close()
        return

    session = PtySession(cwd=os.path.expanduser("~"))
    try:
        session.spawn()
    except Exception as e:
        await websocket.send_json({"type": "error", "message": f"Failed to start shell: {e}"})
        await websocket.close()
        return

    loop = asyncio.get_event_loop()
    output_queue: asyncio.Queue = asyncio.Queue()

    def on_readable():
        try:
            data = os.read(session.fd, 65536)
        except OSError:
            data = b""
        if data:
            output_queue.put_nowait(data)
        else:
            try:
                loop.remove_reader(session.fd)
            except Exception:
                pass
            output_queue.put_nowait(None)

    loop.add_reader(session.fd, on_readable)

    async def sender_loop():
        while True:
            data = await output_queue.get()
            if data is None:
                await websocket.send_json({"type": "exit"})
                break
            await websocket.send_json({"type": "output", "data": data.decode(errors="replace")})

    sender_task = asyncio.create_task(sender_loop())

    try:
        while True:
            raw = await websocket.receive_text()
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError:
                continue
            mtype = payload.get("type")
            if mtype == "input":
                session.write(payload.get("data", "").encode())
            elif mtype == "resize":
                session.resize(int(payload.get("rows", 24)), int(payload.get("cols", 80)))
    except WebSocketDisconnect:
        pass
    finally:
        try:
            loop.remove_reader(session.fd)
        except Exception:
            pass
        sender_task.cancel()
        session.close()
