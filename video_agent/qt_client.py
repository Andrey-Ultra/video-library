"""Asynchronous, cancellable access to the private desktop HTTP service."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from typing import Any

from PySide6.QtCore import QByteArray, QObject, QUrl, QUrlQuery, Signal
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest


class ApiClient(QObject):
    """Deliver JSON or binary responses without blocking the Qt GUI thread.

    Callbacks run on the GUI thread. Aborting a request suppresses its callbacks;
    owners must still reject older responses when a newer read replaces one.
    """

    errorOccurred = Signal(str)

    def __init__(self, base_url: str, parent: QObject | None = None):
        super().__init__(parent)
        self.base_url = base_url.rstrip("/")
        origin = QUrl(self.base_url)
        if origin.scheme() != "http" or origin.host() not in {"127.0.0.1", "localhost", "::1"}:
            raise ValueError("The desktop service must use a local HTTP address")
        if origin.userInfo() or origin.hasQuery() or origin.hasFragment():
            raise ValueError("The desktop service address must not contain credentials, query or fragment")
        self.manager = QNetworkAccessManager(self)
        self._pending: set[QNetworkReply] = set()

    def request(
        self,
        path: str,
        *,
        method: str = "GET",
        body: Any = None,
        params: Mapping[str, Any] | None = None,
        on_success: Callable[[Any], None] | None = None,
        on_error: Callable[[str], None] | None = None,
    ) -> QNetworkReply:
        url = QUrl(self.base_url + "/" + path.lstrip("/"))
        if params:
            query = QUrlQuery()
            for key, value in params.items():
                if value is not None:
                    query.addQueryItem(str(key), str(value))
            url.setQuery(query)
        request = QNetworkRequest(url)
        request.setTransferTimeout(45_000)
        request.setRawHeader(b"X-Video-Agent", b"local")
        request.setRawHeader(b"Accept", b"application/json")
        payload = QByteArray()
        if body is not None:
            payload = QByteArray(json.dumps(body, ensure_ascii=False).encode("utf-8"))
            request.setHeader(QNetworkRequest.KnownHeaders.ContentTypeHeader, "application/json")
        reply = self.manager.sendCustomRequest(request, method.upper().encode("ascii"), payload)
        self._pending.add(reply)
        reply.finished.connect(lambda: self._finished(reply, on_success, on_error))
        return reply

    def _finished(self, reply, on_success, on_error):
        self._pending.discard(reply)
        try:
            if reply.property("video_library_cancelled"):
                return
            raw = bytes(reply.readAll())
            status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
            content_type = bytes(reply.rawHeader("Content-Type")).decode("ascii", errors="replace")
            parsed = None
            decoded_json = False
            if "json" in content_type or raw[:1] in (b"{", b"["):
                try:
                    parsed = json.loads(raw.decode("utf-8"))
                    decoded_json = True
                except (ValueError, UnicodeError):
                    if status is not None and 200 <= int(status) < 300:
                        self._failed("The local service returned an unreadable response", on_error)
                        return
            if (
                reply.error() != QNetworkReply.NetworkError.NoError
                or status is None
                or not 200 <= int(status) < 300
            ):
                message = parsed.get("detail") if isinstance(parsed, dict) else None
                if not isinstance(message, str):
                    message = (
                        json.dumps(message, ensure_ascii=False)
                        if message is not None
                        else reply.errorString()
                    )
                self._failed(message or "The local service request failed", on_error)
                return
            if on_success:
                on_success(parsed if decoded_json else raw)
        finally:
            reply.deleteLater()

    def _failed(self, message: str, callback):
        if callback:
            callback(message)
        else:
            self.errorOccurred.emit(message)

    @staticmethod
    def abort(reply: QNetworkReply | None):
        if reply is None:
            return
        try:
            reply.setProperty("video_library_cancelled", True)
            if not reply.isFinished():
                reply.abort()
        except RuntimeError:
            pass  # Qt may already have deleted the completed reply.

    def close(self):
        for reply in list(self._pending):
            self.abort(reply)
