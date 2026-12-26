"""Amazon SES on its v2 HTTP API (https://docs.aws.amazon.com/ses/latest/APIReference-V2/),
signed with AWS Signature Version 4 (sigv4.py), through the safe fetcher to
email.<region>.amazonaws.com alone. Its bounces and complaints come through Amazon SNS, whose
messages are signed with a certificate of SNS's
(https://docs.aws.amazon.com/sns/latest/dg/sns-verify-signature-of-message.html).

**The account** is one string: "<region>:<access key id>:<secret access key>", and optionally
":<configuration set>" after it, the set whose event destination is the SNS topic (without one,
the identity's own SNS notifications are used). A string of another shape is the account's
refusal, as a bad key is.

**Sending:** one POST /v2/email/outbound-emails (SendEmail). SES knows no idempotency key, so a
repeat is kept safe by never calling a try "later" that may have reached SES: only one that
certainly didn't (the address of SES not found, the connection refused or not made in time, the
fetcher's refusal before any byte left) and SES's own "not now" (429, 503 and its throttling
errors), after which it processed nothing. An answer that never came after the request left,
and any other 5xx, is "unknown", and so not tried again. 401, 403 and the errors of the
account itself (suspended, sending paused, a MAIL FROM domain not verified, a configuration set
it hasn't) are the account's refusal ("account"); another 4xx is "refused" ("address").

**A domain** (GetEmailIdentity, else CreateEmailIdentity with Easy DKIM): its three DKIM
tokens are the CNAME records to add, and a custom MAIL FROM domain, when the identity has one,
its MX and TXT records. SES checks the DNS by itself; "verified" once SES lets it send.

**The webhook** is an SNS subscription (HTTPS) to the topic SES publishes to. Its secret
(TAKEONE_SENDER_WEBHOOK_SECRET) is the topic's ARN, or several, space- or comma-separated: SNS's
signature proves only that SNS sent a message, so the topic says it is ours. The signing
certificate is fetched only from https://sns.<the topic's region>.amazonaws.com/... ending in
.pem, through the safe fetcher, and kept a while. A SubscriptionConfirmation from our topic is
confirmed by fetching its SubscribeURL (on the same host rule). A message more than TOLERANCE
off is refused, so the view's ten minutes of seen ids count every repeat once; SNS's default
delivery policy retries within about a minute. Raw message delivery has no signature, so it is
not supported.

The secret goes into the signing key only: no error, repr or log here holds it, nor an
address; what SES and SNS answer is read for its ids and states, never logged."""

from __future__ import annotations

import base64
import binascii
import json
import logging
import re
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from urllib.parse import quote, urlsplit

from takeone_core.contracts.notify import (
    AccountRefused,
    BadSignature,
    Domain,
    DomainRecord,
    MailEvent,
    Message,
    Sent,
)
from takeone_core.contracts.notify import (
    Unanswered as ServiceUnanswered,
)
from takeone_core.fetch import Fetcher, FetchError, never_connected

from . import sigv4

logger = logging.getLogger("takeone.mail")

SERVICE = "ses"
USER_AGENT = "take.one-mail/1.0 (+https://take.one)"
MAX_ANSWER = 256 * 1024
MAX_CERTIFICATE = 16 * 1024
TOLERANCE = 5 * 60  # seconds an SNS message's timestamp may be off
CHECK_WITHIN = 6.0  # seconds for each call of a domain check, inside a request
CERTIFICATES_FOR = 24 * 3600  # seconds a fetched signing certificate is kept
REGION = re.compile(r"[a-z]{2}(-[a-z]+)+-\d{1,2}")
ACCESS_KEY_ID = re.compile(r"[A-Z0-9]{16,128}")
CONFIGURATION_SET = re.compile(r"[A-Za-z0-9_-]{1,64}")
TOPIC_ARN = re.compile(r"arn:aws[a-z-]*:sns:([a-z0-9-]+):\d{12}:[A-Za-z0-9_.-]{1,256}")
# SES's errors that are the account's, whatever their code; and its "not now".
ACCOUNT_ERRORS = frozenset(
    {
        "AccessDeniedException",
        "AccountSuspendedException",
        "InvalidClientTokenId",
        "InvalidSignatureException",
        "MailFromDomainNotVerifiedException",
        "SendingPausedException",
        "SignatureDoesNotMatch",
        "UnrecognizedClientException",
        "ConfigurationSetDoesNotExistException",
        # In the sandbox, or a From the account hasn't verified: the account's, not the address's.
        "MessageRejected",
    }
)
LATER_ERRORS = frozenset(
    {"TooManyRequestsException", "ThrottlingException", "LimitExceededException"}
)
DKIM_STATE = {"SUCCESS": True}
FOR_GOOD = "Permanent"


class Unanswered(ServiceUnanswered):
    """SES or SNS answered something else than it documents, or not at all."""


@dataclass(frozen=True)
class Account:
    region: str
    access_key_id: str
    secret: str = field(repr=False)
    configuration_set: str = ""

    @property
    def host(self) -> str:
        return f"email.{self.region}.amazonaws.com"


def account_of(account: str) -> Account | None:
    """The account's parts, or None for a string of another shape."""
    parts = account.strip().split(":")
    if len(parts) not in (3, 4):
        return None
    region, key_id, secret = parts[:3]
    configuration_set = parts[3] if len(parts) == 4 else ""
    if not (REGION.fullmatch(region) and ACCESS_KEY_ID.fullmatch(key_id) and secret):
        return None
    if configuration_set and not CONFIGURATION_SET.fullmatch(configuration_set):
        return None
    return Account(region, key_id, secret, configuration_set)


@dataclass
class SES:
    name: str = "ses"
    title: str = "Amazon SES"
    # What Settings, Mail says of the key to paste.
    key_help: str = (
        "region:access key id:secret access key, and :configuration set if you use one (like "
        "eu-west-1:AKIA…:…:take-one), of an IAM user that may send and verify identities."
    )
    # For tests: the safe fetcher's resolver and transport (None: the settings' defaults), and
    # the clock that dates a signature.
    resolver: object = None
    transport: object = None
    now: Callable[[], datetime] = field(default=lambda: datetime.now(UTC), repr=False)
    _certificates: dict = field(default_factory=dict, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    # --- sending ------------------------------------------------------------------------

    def send(self, account: str, message: Message, *, wait: float, within: float) -> Sent:
        found = account_of(account)
        if found is None:
            return Sent("refused", error="account")
        simple: dict = {
            "Subject": {"Data": message.subject, "Charset": "UTF-8"},
            "Body": {"Text": {"Data": message.text, "Charset": "UTF-8"}},
        }
        if message.headers:
            simple["Headers"] = [{"Name": k, "Value": v} for k, v in message.headers.items()]
        payload: dict = {
            "FromEmailAddress": message.from_email,
            "Destination": {"ToAddresses": [message.to]},
            "Content": {"Simple": simple},
        }
        if message.reply_to:
            payload["ReplyToAddresses"] = [message.reply_to]
        if found.configuration_set:
            payload["ConfigurationSetName"] = found.configuration_set
        reached = [False]
        try:
            answer = self._call(
                found, "POST", "/v2/email/outbound-emails", payload, wait, within, reached
            )
        except FetchError as error:
            if not reached[0] or never_connected(error):
                return Sent("later", error="network")
            return Sent("unknown", error="network")  # it may have reached SES
        except Exception as error:
            return Sent("unknown", error=type(error).__name__)
        status, code = answer.status, _error_code(answer)
        if 200 <= status < 300:
            sent = _json(answer.content)
            message_id = sent.get("MessageId") if isinstance(sent, dict) else None
            if not isinstance(message_id, str) or not message_id:
                # sent, but its events will find no website
                logger.warning("mail.no_id provider=ses code=%s", status)
                message_id = ""
            return Sent("sent", message_id, code=status)
        if status == 429 or code in LATER_ERRORS:
            return Sent("later", error="rate", code=status)
        if status == 503:
            return Sent("later", error="server", code=status)
        if status >= 500:
            return Sent("unknown", error="server", code=status)
        if status in (401, 403) or code in ACCOUNT_ERRORS:
            return Sent("refused", error="account", code=status)
        return Sent("refused", error="address", code=status)

    # --- a sending domain ---------------------------------------------------------------

    def check_domain(self, account: str, domain: str) -> Domain:
        found = account_of(account)
        if found is None:
            raise AccountRefused("not an SES account (region:access key id:secret)")
        name = domain.strip().lower().rstrip(".")
        path = f"/v2/email/identities/{quote(name, safe='')}"
        answer = self._checked(found, "GET", path)
        if answer.status == 404:
            answer = self._checked(found, "POST", "/v2/email/identities", {"EmailIdentity": name})
        if not 200 <= answer.status < 300:
            raise Unanswered(f"SES answered {answer.status}")
        identity = _json(answer.content)
        if not isinstance(identity, dict):
            raise Unanswered("not an object")
        return _domain(name, found.region, identity)

    def _checked(self, account: Account, method: str, path: str, payload: dict | None = None):
        answer = self._call(account, method, path, payload, CHECK_WITHIN, CHECK_WITHIN)
        if answer.status in (401, 403) or _error_code(answer) in ACCOUNT_ERRORS:
            raise AccountRefused(f"SES refused the account ({answer.status})")
        return answer

    def _call(
        self,
        account: Account,
        method: str,
        path: str,
        payload: dict | None,
        wait: float,
        within: float,
        reached: list | None = None,
    ):
        url = f"https://{account.host}{path}"
        body = b"" if payload is None else json.dumps(payload).encode()
        more = {"Content-Type": "application/json"} if payload is not None else {}
        headers = sigv4.signed_headers(
            method,
            url,
            body,
            region=account.region,
            service=SERVICE,
            access_key_id=account.access_key_id,
            secret=account.secret,
            now=self.now(),
            headers=more,
        )
        fetcher = self._fetcher(
            frozenset({account.host}),
            wait,
            within,
            MAX_ANSWER,
            {**headers, "Accept": "application/json"},
        )
        if reached is not None:
            fetcher.transport = _noting(fetcher.transport, reached)
        if method == "GET":
            return fetcher.fetch(url)
        return fetcher.post(url, body)

    def _fetcher(
        self, hosts: frozenset, wait: float, within: float, most: int, headers: dict | None = None
    ) -> Fetcher:
        return Fetcher(
            resolver=self.resolver,
            transport=self.transport,
            only_hosts=hosts,
            respect_robots=False,
            max_redirects=0,
            max_bytes=most,
            connect_timeout=wait,
            total_timeout=within,
            user_agent=USER_AGENT,
            headers=headers or {},
        )

    # --- the webhook --------------------------------------------------------------------

    def read_webhook(self, body: bytes, headers: Mapping[str, str], secret: str) -> list[MailEvent]:
        topics = {each for each in re.split(r"[\s,]+", secret or "") if each}
        if not topics:
            raise BadSignature("no topic of ours")
        found = json.loads(body)
        if not isinstance(found, dict):
            raise ValueError("not an SNS message")
        envelope = {k: v for k, v in found.items() if isinstance(v, str)}
        self._verify(envelope, topics)
        kind, message_id = envelope.get("Type"), envelope.get("MessageId", "")
        if kind == "SubscriptionConfirmation":
            self._confirm(envelope)
            return []
        if kind != "Notification":
            return []  # UnsubscribeConfirmation, or what SNS may add
        told = _json(envelope.get("Message", "").encode())
        if not isinstance(told, dict):
            return []  # signed by SNS for our topic, but not SES's (a test message)
        return _events(told, message_id)

    def _verify(self, envelope: dict[str, str], topics: set[str]) -> None:
        """BadSignature unless SNS signed it, for one of `topics`, within TOLERANCE of now."""
        topic = envelope.get("TopicArn", "")
        arn = TOPIC_ARN.fullmatch(topic)
        if arn is None or topic not in topics:
            raise BadSignature("not a topic of ours")
        region = arn.group(1)
        version = envelope.get("SignatureVersion")
        if version not in ("1", "2"):
            raise BadSignature("unsigned")
        try:
            signature = base64.b64decode(envelope.get("Signature", ""), validate=True)
            when = datetime.fromisoformat(envelope.get("Timestamp", "").replace("Z", "+00:00"))
        except (ValueError, binascii.Error):
            raise BadSignature("unreadable") from None
        if when.tzinfo is None or abs(time.time() - when.timestamp()) > TOLERANCE:
            raise BadSignature("too old or too new")
        cert_url = envelope.get("SigningCertURL", "")
        if not _on_sns(cert_url, region) or not urlsplit(cert_url).path.endswith(".pem"):
            raise BadSignature("a certificate not of SNS")
        to_sign = _string_to_sign(envelope)
        if to_sign is None:
            raise BadSignature("unsigned")
        public_key = self._certificate(cert_url)
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding, rsa

        if not isinstance(public_key, rsa.RSAPublicKey):
            raise BadSignature("not an RSA certificate")
        digest = hashes.SHA1() if version == "1" else hashes.SHA256()  # noqa: S303 - SNS's v1
        try:
            public_key.verify(signature, to_sign, padding.PKCS1v15(), digest)
        except InvalidSignature:
            raise BadSignature("no signature holds") from None

    def _certificate(self, url: str):
        """The public key of SNS's certificate at `url`, fetched once a day at most."""
        with self._lock:
            kept = self._certificates.get(url)
        if kept is not None and time.monotonic() - kept[0] < CERTIFICATES_FOR:
            return kept[1]
        from cryptography import x509

        host = urlsplit(url).hostname or ""
        try:
            answer = self._fetcher(frozenset({host}), 5.0, 8.0, MAX_CERTIFICATE).fetch(url)
        except FetchError:
            raise Unanswered("SNS's certificate could not be fetched") from None
        if answer.status != 200:
            raise Unanswered(f"SNS answered {answer.status} for its certificate")
        try:
            certificate = x509.load_pem_x509_certificate(answer.content)
        except ValueError:
            raise BadSignature("not a certificate") from None
        now = datetime.now(UTC)
        if not certificate.not_valid_before_utc <= now <= certificate.not_valid_after_utc:
            raise BadSignature("an expired certificate")
        public_key = certificate.public_key()
        with self._lock:
            if len(self._certificates) > 32:
                self._certificates.clear()
            self._certificates[url] = (time.monotonic(), public_key)
        return public_key

    def _confirm(self, envelope: dict[str, str]) -> None:
        """Subscribe to our topic, as SNS asks: a GET of its SubscribeURL."""
        region = TOPIC_ARN.fullmatch(envelope["TopicArn"]).group(1)
        url = envelope.get("SubscribeURL", "")
        if not _on_sns(url, region):
            raise BadSignature("a subscription not of SNS")
        host = urlsplit(url).hostname or ""
        try:
            answer = self._fetcher(frozenset({host}), 5.0, 8.0, MAX_ANSWER).fetch(url)
        except FetchError:
            raise Unanswered("the subscription could not be confirmed") from None
        if answer.status != 200:
            raise Unanswered(f"SNS answered {answer.status} to the subscription")
        logger.info("mail.subscribed provider=ses")


def _noting(transport, reached: list):
    """`transport`, noting in `reached` that a request went to it."""

    def noted(request):
        reached[0] = True
        return transport(request)

    return noted


def _error_code(answer) -> str:
    """SES's error name: its x-amzn-ErrorType header, or the body's __type or code."""
    named = answer.headers.get("x-amzn-errortype", "")
    if not named and not 200 <= answer.status < 300:
        found = _json(answer.content)
        if isinstance(found, dict):
            named = str(found.get("__type") or found.get("code") or found.get("Code") or "")
    return named.split(":")[0].rsplit("#", 1)[-1].strip()


def _on_sns(url: str, region: str) -> bool:
    parts = urlsplit(url)
    return (
        parts.scheme == "https"
        and parts.hostname == f"sns.{region}.amazonaws.com"
        and parts.port in (None, 443)
        and not parts.username
        and not parts.password
    )


# The fields SNS signs, in order, by the message's type; "Subject" only when it has one.
SIGNED_FIELDS = {
    "Notification": ("Message", "MessageId", "Subject", "Timestamp", "TopicArn", "Type"),
    "SubscriptionConfirmation": (
        "Message",
        "MessageId",
        "SubscribeURL",
        "Timestamp",
        "Token",
        "TopicArn",
        "Type",
    ),
}
SIGNED_FIELDS["UnsubscribeConfirmation"] = SIGNED_FIELDS["SubscriptionConfirmation"]


def _string_to_sign(envelope: dict[str, str]) -> bytes | None:
    names = SIGNED_FIELDS.get(envelope.get("Type", ""))
    if names is None:
        return None
    lines = []
    for name in names:
        if name not in envelope:
            if name == "Subject":
                continue
            return None
        lines.append(f"{name}\n{envelope[name]}\n")
    return "".join(lines).encode()


def _events(told: dict, event_id: str) -> list[MailEvent]:
    """SES's notification (an identity's: notificationType; a configuration set's: eventType)
    as one event for each address it names."""
    kind = told.get("notificationType") or told.get("eventType")
    mail = told.get("mail")
    message_id = mail.get("messageId") if isinstance(mail, dict) else None
    if not isinstance(message_id, str) or not message_id:
        return []
    if kind == "Bounce":
        bounce = told.get("bounce") if isinstance(told.get("bounce"), dict) else {}
        said = "bounced" if bounce.get("bounceType") == FOR_GOOD else "soft_bounced"
        addresses = _addresses(bounce.get("bouncedRecipients"))
    elif kind == "Complaint":
        complaint = told.get("complaint") if isinstance(told.get("complaint"), dict) else {}
        if str(complaint.get("complaintFeedbackType", "")).lower() == "not-spam":
            return []  # the reader said it is no spam: no objection
        said = "complained"
        addresses = _addresses(complaint.get("complainedRecipients"))
    elif kind == "Delivery":
        delivery = told.get("delivery") if isinstance(told.get("delivery"), dict) else {}
        said = "delivered"
        recipients = delivery.get("recipients")
        addresses = (
            [a for a in recipients if isinstance(a, str)] if isinstance(recipients, list) else []
        )
    else:
        return []
    return [MailEvent(said, message_id, address, event_id) for address in addresses]


def _addresses(recipients) -> list[str]:
    if not isinstance(recipients, list):
        return []
    found = []
    for each in recipients:
        address = each.get("emailAddress") if isinstance(each, dict) else None
        if isinstance(address, str) and address:
            found.append(address)
    return found


def _json(content: bytes):
    try:
        return json.loads(content)
    except (ValueError, UnicodeDecodeError):
        return None


def _domain(name: str, region: str, identity: dict) -> Domain:
    dkim = (
        identity.get("DkimAttributes") if isinstance(identity.get("DkimAttributes"), dict) else {}
    )
    dkim_status = str(dkim.get("Status", ""))
    tokens = dkim.get("Tokens") if isinstance(dkim.get("Tokens"), list) else []
    records = [
        DomainRecord(
            kind="CNAME",
            name=f"{token}._domainkey",
            value=f"{token}.dkim.amazonses.com",
            found=DKIM_STATE.get(dkim_status, False),
        )
        for token in tokens
        if isinstance(token, str) and re.fullmatch(r"[A-Za-z0-9]{1,128}", token)
    ]
    mail_from = identity.get("MailFromAttributes")
    if isinstance(mail_from, dict) and mail_from.get("MailFromDomain"):
        sub = str(mail_from["MailFromDomain"]).lower().rstrip(".")
        sub = sub.removesuffix(f".{name}")
        there = str(mail_from.get("MailFromDomainStatus", "")) == "SUCCESS"
        records += [
            DomainRecord("MX", sub, f"feedback-smtp.{region}.amazonses.com", there, priority=10),
            DomainRecord("TXT", sub, '"v=spf1 include:amazonses.com ~all"', there),
        ]
    if identity.get("VerifiedForSendingStatus") is True:
        state = "verified"
    elif dkim_status == "FAILED":
        state = "failed"
    else:
        state = "pending"
    return Domain(name, state, tuple(records))
