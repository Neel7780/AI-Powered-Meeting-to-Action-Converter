"""Bound request bodies before FastAPI can spool multipart uploads."""

from fastapi import HTTPException, Request, status
from fastapi.routing import APIRoute
from starlette.types import Message

TRANSCRIPT_UPLOAD_BYTES = 10 * 1024 * 1024
AUDIO_UPLOAD_BYTES = 50 * 1024 * 1024
MULTIPART_OVERHEAD_BYTES = 1024 * 1024


class MeetingUploadRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()
        body_limits = {
            "/meetings/{meeting_id}/transcript": TRANSCRIPT_UPLOAD_BYTES,
            "/meetings/{meeting_id}/audio": AUDIO_UPLOAD_BYTES,
        }
        max_file_bytes = next((limit for path, limit in body_limits.items() if self.path.endswith(path)), None)
        if max_file_bytes is None or "POST" not in self.methods:
            return handler
        max_body_bytes = max_file_bytes + MULTIPART_OVERHEAD_BYTES

        async def limited_upload(request: Request):
            content_length = request.headers.get("content-length", "")
            if content_length.isascii() and content_length.isdecimal():
                if len(content_length) > 20 or int(content_length) > max_body_bytes:
                    raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Upload body exceeds the size limit")

            bytes_read = 0
            exceeded = False

            async def limited_receive() -> Message:
                nonlocal bytes_read, exceeded
                message = await request.receive()
                bytes_read += len(message.get("body", b""))
                if bytes_read > max_body_bytes:
                    exceeded = True
                    # The multipart parser closes its temporary files on OSError.
                    raise OSError("Upload body exceeds the size limit")
                return message

            try:
                return await handler(Request(request.scope, receive=limited_receive))
            except Exception:
                if exceeded:
                    raise HTTPException(
                        status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Upload body exceeds the size limit"
                    ) from None
                raise

        return limited_upload
