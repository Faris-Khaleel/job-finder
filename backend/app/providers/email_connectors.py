"""Email account connectors: Gmail, Microsoft Graph and IMAP/SMTP fallback.

Connectors return normalized message dictionaries and send replies through the
same account. Credentials come from the encrypted secret store and are never
logged. Tests inject a fake connector; live use requires the operator to
connect an account with the matching provider settings.
"""

from __future__ import annotations

import base64
import contextlib
import email
import imaplib
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from email.utils import getaddresses, parsedate_to_datetime
from typing import Any
from urllib.parse import quote

import httpx

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def _parse_dt(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    text = str(value).strip()
    if not text:
        return None
    try:
        parsed = parsedate_to_datetime(text)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    except Exception:
        pass
    try:
        from dateutil import parser as date_parser

        parsed = date_parser.parse(text)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    except Exception:
        return None


def _address_list(value: Any) -> list[str]:
    if not value:
        return []
    if isinstance(value, list):
        out: list[str] = []
        for item in value:
            if isinstance(item, dict):
                addr = (
                    item.get("email")
                    or item.get("address")
                    or item.get("EmailAddress", {}).get("Address")
                )
                if addr:
                    out.append(str(addr).lower())
            elif item:
                out.extend(_address_list(str(item)))
        return out
    return [addr.lower() for _name, addr in getaddresses([str(value)]) if addr]


class EmailConnector:
    name = "base"

    def fetch(
        self,
        *,
        cursor: dict[str, Any] | None = None,
        initial_days: int = 90,
        limit: int = 100,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        raise NotImplementedError

    def send(
        self,
        *,
        to_address: str,
        subject: str,
        body: str,
        in_reply_to_provider_id: str | None = None,
        attachments: list[tuple[str, bytes]] | None = None,
    ) -> str:
        raise NotImplementedError


class GmailConnector(EmailConnector):
    name = "gmail"

    def __init__(
        self,
        config: dict[str, Any],
        *,
        http_factory: Callable[[], httpx.Client] | None = None,
    ) -> None:
        self.config = config
        self.http_factory = http_factory or (lambda: httpx.Client(timeout=20.0))

    def _token(self) -> str:
        if self.config.get("access_token") and not self.config.get("refresh_token"):
            return str(self.config["access_token"])
        client_id = str(self.config.get("client_id") or "")
        client_secret = str(self.config.get("client_secret") or "")
        refresh = str(self.config.get("refresh_token") or "")
        if not (client_id and client_secret and refresh):
            raise ValueError("Gmail config requires client_id, client_secret and refresh_token")
        with self.http_factory() as client:
            response = client.post(
                "https://oauth2.googleapis.com/token",
                data={
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "refresh_token": refresh,
                    "grant_type": "refresh_token",
                },
            )
            response.raise_for_status()
            payload = response.json()
        token = payload.get("access_token")
        if not token:
            raise ValueError("Gmail token refresh returned no access_token")
        return str(token)

    def fetch(
        self,
        *,
        cursor: dict[str, Any] | None = None,
        initial_days: int = 90,
        limit: int = 100,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        token = self._token()
        after = int((datetime.now(UTC) - timedelta(days=initial_days)).timestamp())
        query = f"in:inbox after:{after}"
        headers = {"Authorization": f"Bearer {token}"}
        messages: list[dict[str, Any]] = []
        new_cursor = dict(cursor or {})
        with self.http_factory() as client:
            listing = client.get(
                "https://gmail.googleapis.com/gmail/v1/users/me/messages",
                params={"maxResults": min(max(1, limit), 100), "q": query},
                headers=headers,
            )
            listing.raise_for_status()
            ids = [item["id"] for item in listing.json().get("messages", []) if item.get("id")]
            latest_internal = int(new_cursor.get("latest_internal_date") or 0)
            for msg_id in ids[:limit]:
                resp = client.get(
                    f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{quote(msg_id)}",
                    params={"format": "full"},
                    headers=headers,
                )
                if resp.status_code != 200:
                    continue
                item = resp.json()
                payload = item.get("payload") or {}
                hdrs = {
                    h.get("name", "").lower(): h.get("value", "")
                    for h in payload.get("headers", [])
                }
                body_text = _gmail_body_text(payload)
                internal = int(item.get("internalDate") or 0)
                latest_internal = max(latest_internal, internal)
                received = (
                    datetime.fromtimestamp(internal / 1000, tz=UTC)
                    if internal
                    else _parse_dt(hdrs.get("date"))
                )
                messages.append(
                    {
                        "provider_message_id": str(item.get("id") or msg_id),
                        "provider_thread_id": str(item.get("threadId") or ""),
                        "subject": hdrs.get("subject") or "",
                        "from_address": (_address_list(hdrs.get("from")) or [""])[0],
                        "to_addresses": _address_list(hdrs.get("to")),
                        "cc_addresses": _address_list(hdrs.get("cc")),
                        "snippet": str(item.get("snippet") or "")[:500],
                        "body_text": body_text[:20000],
                        "received_at": received,
                        "direction": "inbound",
                        "attachments": [],
                        "raw_ref": f"gmail:{item.get('id') or msg_id}",
                    }
                )
        new_cursor["latest_internal_date"] = latest_internal
        return messages, new_cursor

    def send(
        self,
        *,
        to_address: str,
        subject: str,
        body: str,
        in_reply_to_provider_id: str | None = None,
        attachments: list[tuple[str, bytes]] | None = None,
    ) -> str:
        token = self._token()
        msg = EmailMessage()
        msg["To"] = to_address
        msg["From"] = str(self.config.get("email_address") or self.config.get("username") or "")
        msg["Subject"] = subject
        if in_reply_to_provider_id:
            msg["In-Reply-To"] = in_reply_to_provider_id
        msg.set_content(body)
        for filename, data in attachments or []:
            msg.add_attachment(
                data,
                maintype="application",
                subtype="pdf" if filename.lower().endswith(".pdf") else "octet-stream",
                filename=filename,
            )
        raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
        with self.http_factory() as client:
            resp = client.post(
                "https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
                headers={"Authorization": f"Bearer {token}"},
                json={
                    "raw": raw,
                    **({"threadId": in_reply_to_provider_id} if in_reply_to_provider_id else {}),
                },
            )
            resp.raise_for_status()
            payload = resp.json()
        return str(payload.get("id") or "")


def _gmail_body_text(payload: dict[str, Any]) -> str:
    def walk(part: dict[str, Any]) -> str:
        mime = str(part.get("mimeType") or "")
        if mime == "text/plain" and part.get("body", {}).get("data"):
            data = str(part["body"]["data"])
            data += "=" * (-len(data) % 4)
            return base64.urlsafe_b64decode(data).decode("utf-8", errors="replace")
        chunks = []
        for child in part.get("parts") or []:
            chunks.append(walk(child))
        return "\n".join(chunk for chunk in chunks if chunk)

    return walk(payload).strip()


class GraphConnector(EmailConnector):
    name = "microsoft"

    def __init__(
        self,
        config: dict[str, Any],
        *,
        http_factory: Callable[[], httpx.Client] | None = None,
    ) -> None:
        self.config = config
        self.http_factory = http_factory or (lambda: httpx.Client(timeout=20.0))

    def _token(self) -> str:
        if self.config.get("access_token") and not self.config.get("refresh_token"):
            return str(self.config["access_token"])
        tenant = str(self.config.get("tenant_id") or "common")
        client_id = str(self.config.get("client_id") or "")
        client_secret = str(self.config.get("client_secret") or "")
        refresh = str(self.config.get("refresh_token") or "")
        if not (client_id and client_secret and refresh):
            raise ValueError("Microsoft config requires client_id, client_secret and refresh_token")
        with self.http_factory() as client:
            resp = client.post(
                f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token",
                data={
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "refresh_token": refresh,
                    "grant_type": "refresh_token",
                    "scope": "https://graph.microsoft.com/.default offline_access",
                },
            )
            resp.raise_for_status()
            payload = resp.json()
        token = payload.get("access_token")
        if not token:
            raise ValueError("Microsoft token refresh returned no access_token")
        return str(token)

    def fetch(
        self,
        *,
        cursor: dict[str, Any] | None = None,
        initial_days: int = 90,
        limit: int = 100,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        token = self._token()
        since = (datetime.now(UTC) - timedelta(days=initial_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
        headers = {"Authorization": f"Bearer {token}"}
        messages: list[dict[str, Any]] = []
        with self.http_factory() as client:
            resp = client.get(
                "https://graph.microsoft.com/v1.0/me/mailFolders/inbox/messages",
                params={
                    "$top": min(max(1, limit), 100),
                    "$orderby": "receivedDateTime desc",
                    "$filter": f"receivedDateTime ge {since}",
                    "$select": (
                        "id,internetMessageId,conversationId,subject,from,toRecipients,"
                        "ccRecipients,receivedDateTime,bodyPreview,body"
                    ),
                },
                headers=headers,
            )
            resp.raise_for_status()
            for item in resp.json().get("value", [])[:limit]:
                body = item.get("body") or {}
                body_text = str(body.get("content") or "")
                if str(body.get("contentType") or "").lower() == "html":
                    from bs4 import BeautifulSoup

                    body_text = BeautifulSoup(body_text, "lxml").get_text("\n")
                messages.append(
                    {
                        "provider_message_id": str(
                            item.get("internetMessageId") or item.get("id") or ""
                        ),
                        "provider_thread_id": str(item.get("conversationId") or ""),
                        "subject": item.get("subject") or "",
                        "from_address": (_address_list(item.get("from") or {}) or [""])[0],
                        "to_addresses": _address_list(item.get("toRecipients") or []),
                        "cc_addresses": _address_list(item.get("ccRecipients") or []),
                        "snippet": str(item.get("bodyPreview") or "")[:500],
                        "body_text": body_text[:20000],
                        "received_at": _parse_dt(item.get("receivedDateTime")),
                        "direction": "inbound",
                        "attachments": [],
                        "raw_ref": f"graph:{item.get('id')}",
                    }
                )
        return messages, {"last_sync": datetime.now(UTC).isoformat()}

    def send(
        self,
        *,
        to_address: str,
        subject: str,
        body: str,
        in_reply_to_provider_id: str | None = None,
        attachments: list[tuple[str, bytes]] | None = None,
    ) -> str:
        token = self._token()
        payload = {
            "message": {
                "subject": subject,
                "body": {"contentType": "Text", "content": body},
                "toRecipients": [{"emailAddress": {"address": to_address}}],
            },
            "saveToSentItems": True,
        }
        if attachments:
            payload["message"]["attachments"] = [
                {
                    "@odata.type": "#microsoft.graph.fileAttachment",
                    "name": filename,
                    "contentBytes": base64.b64encode(data).decode(),
                }
                for filename, data in attachments
            ]
        with self.http_factory() as client:
            resp = client.post(
                "https://graph.microsoft.com/v1.0/me/sendMail",
                headers={"Authorization": f"Bearer {token}"},
                json=payload,
            )
            resp.raise_for_status()
        return f"graph-sent:{datetime.now(UTC).timestamp()}"


class ImapConnector(EmailConnector):
    name = "imap"

    def __init__(
        self,
        config: dict[str, Any],
        *,
        imap_factory: Callable[..., Any] | None = None,
        smtp_sender: Callable[..., str] | None = None,
    ) -> None:
        self.config = config
        self.imap_factory = imap_factory or imaplib.IMAP4_SSL
        if smtp_sender is None:
            from app.channels.email import send_via_smtp

            smtp_sender = send_via_smtp
        self.smtp_sender = smtp_sender

    def fetch(
        self,
        *,
        cursor: dict[str, Any] | None = None,
        initial_days: int = 90,
        limit: int = 100,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        host = str(self.config.get("imap_host") or self.config.get("host") or "")
        port = int(self.config.get("imap_port") or self.config.get("port") or 993)
        username = str(self.config.get("username") or self.config.get("email_address") or "")
        password = str(self.config.get("password") or "")
        use_ssl = bool(self.config.get("use_ssl", True))
        if not host or not username or not password:
            raise ValueError("IMAP config requires host, username and password")
        mailbox = str(self.config.get("mailbox") or "INBOX")
        since = (datetime.now(UTC) - timedelta(days=initial_days)).strftime("%d-%b-%Y")
        client = self.imap_factory(host, port) if use_ssl else imaplib.IMAP4(host, port)
        messages: list[dict[str, Any]] = []
        try:
            client.login(username, password)
            client.select(mailbox, readonly=True)
            status, data = client.search(None, "SINCE", since)
            if status != "OK":
                return [], dict(cursor or {})
            ids = (data[0] or b"").split()[-limit:]
            for raw_id in ids:
                status, fetched = client.fetch(raw_id, "(RFC822)")
                if status != "OK" or not fetched:
                    continue
                raw_bytes = next((part[1] for part in fetched if isinstance(part, tuple)), None)
                if not raw_bytes:
                    continue
                msg = email.message_from_bytes(raw_bytes)
                body_text = _imap_body_text(msg)
                timestamp = _parse_dt(msg.get("Date"))
                fetched_ts = timestamp
                messages.append(
                    {
                        "provider_message_id": str(
                            msg.get("Message-ID") or f"imap:{raw_id.decode()}"
                        ).strip(),
                        "provider_thread_id": str(msg.get("Message-ID") or raw_id.decode()).strip(),
                        "subject": msg.get("Subject") or "",
                        "from_address": (_address_list(msg.get("From")) or [""])[0],
                        "to_addresses": _address_list(msg.get("To")),
                        "cc_addresses": _address_list(msg.get("Cc")),
                        "snippet": " ".join(body_text.split())[:500],
                        "body_text": body_text[:20000],
                        "received_at": fetched_ts,
                        "direction": "inbound",
                        "attachments": [
                            {"filename": part.get_filename()}
                            for part in msg.walk()
                            if part.get_filename()
                        ],
                        "raw_ref": f"imap:{mailbox}:{raw_id.decode()}",
                    }
                )
        finally:
            with contextlib.suppress(Exception):
                client.logout()
        return messages, {"last_uid": ids[-1].decode() if ids else (cursor or {}).get("last_uid")}

    def send(
        self,
        *,
        to_address: str,
        subject: str,
        body: str,
        in_reply_to_provider_id: str | None = None,
        attachments: list[tuple[str, bytes]] | None = None,
    ) -> str:
        smtp_config = {
            "host": self.config.get("smtp_host")
            or self.config.get("imap_host")
            or self.config.get("host"),
            "port": int(self.config.get("smtp_port") or 587),
            "username": self.config.get("username") or self.config.get("email_address"),
            "password": self.config.get("password"),
            "from_address": self.config.get("email_address") or self.config.get("username"),
            "from_name": self.config.get("from_name"),
            "use_tls": bool(self.config.get("smtp_use_tls", True)),
            "use_ssl": bool(self.config.get("smtp_use_ssl", False)),
        }
        return self.smtp_sender(smtp_config, to_address, subject, body, attachments or [])


def _imap_body_text(msg: email.message.Message) -> str:
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == "text/plain" and not part.get_filename():
                payload = part.get_payload(decode=True) or b""
                charset = part.get_content_charset() or "utf-8"
                return payload.decode(charset, errors="replace")
        return ""
    payload = msg.get_payload(decode=True) or b""
    charset = msg.get_content_charset() or "utf-8"
    return str(payload.decode(charset, errors="replace"))


def build_connector(account: Any, config: dict[str, Any], *, http_factory=None, imap_factory=None):
    provider = str(getattr(account, "provider", account) or "").lower()
    if provider == "gmail":
        return GmailConnector(config, http_factory=http_factory)
    if provider in {"microsoft", "graph", "microsoft365"}:
        return GraphConnector(config, http_factory=http_factory)
    if provider in {"imap", "smtp", "imap_smtp"}:
        return ImapConnector(config, imap_factory=imap_factory)
    raise ValueError(f"unsupported email provider '{provider}'")


__all__ = [
    "EmailConnector",
    "GmailConnector",
    "GraphConnector",
    "ImapConnector",
    "build_connector",
]
