"""Core's own sender (`SMTP`): the server's email backend, which for SMTP is Django's SMTP
backend with a limit on a whole try, not only on each wait.

Python's SMTP client has one timeout for every single wait: a server that hangs a little at
each step, or whose name has several addresses, takes many times that. Here every wait is at
most `Limit.step` seconds and never goes past the end of the try.

It also knows whether the email itself was on its way (`body_began`): until then the server
can't have taken it. How a try went:

- the server couldn't be reached, was lost or took too long before the email itself was on its
  way, or answered "not now" (4xx): "later";
- the server refused (5xx), or the email can't be built (a bad header): "refused";
- the connection was lost or timed out once the email was on its way: the server may have
  taken it, "unknown".

An error's own text may carry an address: only its class and the reply code are kept."""

import logging
import queue
import smtplib
import socket
import threading
import time
from dataclasses import dataclass, field

from django.conf import settings
from django.core.mail import EmailMessage, get_connection
from django.core.mail.backends.smtp import EmailBackend

from takeone_core.contracts.notify import Message, Outcome, Sent

logger = logging.getLogger("takeone.notify")


@dataclass(frozen=True)
class Limit:
    """`step` seconds for one wait, `total` for the whole try, from now."""

    step: float
    total: float
    started: float = field(default_factory=time.monotonic)

    def wait(self) -> float:
        """How long the next wait may take; TimeoutError when the try is over."""
        left = self.started + self.total - time.monotonic()
        if left <= 0:
            raise TimeoutError("the try took too long")
        return min(self.step, left)


def _addresses(host: str, port: int, limit: Limit) -> list[tuple]:
    """The addresses of `host`. A lookup has no timeout of its own, so it runs in a thread
    that is left behind when it takes too long."""
    answer: queue.SimpleQueue = queue.SimpleQueue()

    def look_up():
        try:
            answer.put(socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM))
        except Exception as error:
            answer.put(error)

    threading.Thread(target=look_up, daemon=True).start()
    try:
        found = answer.get(timeout=limit.wait())
    except queue.Empty:
        raise TimeoutError("the name lookup took too long") from None
    if isinstance(found, Exception):
        raise found
    return [info[4] for info in found]


class _SMTP(smtplib.SMTP):
    limit: Limit  # set on a subclass: the constructor already connects
    body_began = False
    _body_next = False

    def _get_socket(self, host, port, timeout):
        failed: OSError = OSError("the name has no address")
        for address in _addresses(host, port, self.limit):
            wait = self.limit.wait()
            try:
                sock = socket.create_connection(address[:2], wait)
            except OSError as error:
                failed = error
                continue
            sock.settimeout(self.limit.wait())  # for the TLS handshake of SMTP_SSL
            return sock
        raise failed

    def _limit_wait(self) -> None:
        if self.sock is None:
            return  # smtplib says so itself
        try:
            self.sock.settimeout(self.limit.wait())
        except TimeoutError as error:
            self.close()
            raise smtplib.SMTPServerDisconnected(str(error)) from None

    def send(self, s):
        self._limit_wait()
        self.body_began = self.body_began or self._body_next
        super().send(s)

    def getreply(self):
        self._limit_wait()
        code, text = super().getreply()
        self._body_next = code == 354  # the answer to DATA: the email goes next
        if self.sock is not None:  # for the handshake after STARTTLS
            left = self.limit.started + self.limit.total - time.monotonic()
            self.sock.settimeout(min(self.limit.step, max(left, 0.001)))
        return code, text


class _SMTPOverTLS(smtplib.SMTP_SSL, _SMTP):
    """SMTP_SSL wraps the socket that _SMTP connects."""


class LimitedBackend(EmailBackend):
    def __init__(self, *args, limit: Limit, **kwargs):
        super().__init__(*args, timeout=limit.step, **kwargs)
        self.limit = limit

    @property
    def connection_class(self):
        base = _SMTPOverTLS if self.use_ssl else _SMTP
        return type(base.__name__, (base,), {"limit": self.limit})

    @property
    def body_began(self) -> bool:
        return self.connection is not None and self.connection.body_began


# --- the sender ----------------------------------------------------------------------------


def _connection(limit: Limit):
    """A connection of the server's email backend. Only SMTP's can be held to the whole
    `limit` and knows whether the email was on its way; another gets the step's timeout."""
    if settings.EMAIL_BACKEND == "django.core.mail.backends.smtp.EmailBackend":
        return LimitedBackend(limit=limit)
    return get_connection(timeout=limit.step)


class SmtpSender:
    name = "smtp"
    ref = "smtp"

    def send(self, message: Message, *, wait: float, within: float) -> Sent:
        """One try. The connection is opened first, which tells a server that can't be reached
        from one lost later."""
        try:
            email = EmailMessage(
                subject=message.subject,
                body=message.text,
                from_email=message.from_email,
                to=[message.to],
                reply_to=[message.reply_to] if message.reply_to else [],
                headers={**message.headers, "Message-ID": message.key},
            )
            email.message()  # a bad header fails here
            connection = _connection(Limit(wait, within))
            email.connection = connection
        except Exception as error:
            return _sent("refused", error, message)
        try:
            try:
                connection.open()
            except Exception as error:
                return _sent(_answer(error) or "later", error, message)
            try:
                email.send()
            except Exception as error:
                lost = "unknown" if getattr(connection, "body_began", True) else "later"
                return _sent(_answer(error) or lost, error, message)
            return Sent("sent", message.key)
        finally:
            try:
                connection.close()
            except Exception as error:  # how the try went stays as it is
                logger.info("notify.close_failed error=%s", type(error).__name__)


SMTP = SmtpSender()


def _sent(outcome: Outcome, error: Exception, message: Message) -> Sent:
    return Sent(outcome, message.key, type(error).__name__, _code(error))


def _answer(error: Exception) -> Outcome | None:
    """What `error` says about the email; None when the connection failed instead."""
    code = _code(error)
    if code is not None and 400 <= code < 500:
        return "later"
    if code is not None and 500 <= code < 600:
        return "refused"
    # smtplib's errors and the network's are OSErrors: any other is about the email or the
    # settings, and so is a feature the server lacks.
    if isinstance(error, smtplib.SMTPNotSupportedError) or not isinstance(error, OSError):
        return "refused"
    return None


def _code(error: Exception | None) -> int | None:
    """The mail server's reply code, when the error is a reply."""
    if isinstance(error, smtplib.SMTPRecipientsRefused):  # {address: (code, text)}: one
        return next((code for code, _ in error.recipients.values()), None)
    return getattr(error, "smtp_code", None)
