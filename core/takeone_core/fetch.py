"""The safe fetcher: reads pages of a website someone else runs, and nothing else.

Every import feature reads outside websites through this module. It never reaches an
internal address (SSRF) and it caps what one fetch may cost:

- only `http`/`https` on ports 80 and 443, no user:password@ in the address;
- the host is resolved once; if *any* answer is not a public address the fetch is
  refused, and the connection goes to the vetted IP with the original Host header and
  TLS server name (no second lookup, so DNS rebinding can't swap the address);
- IP literals: only the canonical dotted quad or a bracketed IPv6 address, vetted the
  same way; decimal, hex, octal and short forms (2130706433, 0x7f.1, 0177.0.0.1,
  127.1) are refused outright;
- our own hosts (the platform hosts, the base domain and its subdomains, plus
  TAKEONE_FETCH_BLOCKED_HOSTS) and `localhost` are refused by name;
- at most 5 redirects, each target checked like the first address;
- response size (2 MB per page by default), timeouts (5 s to connect, 15 s in all,
  redirects and robots.txt included) and pages per Fetcher (one per job);
- robots.txt is read once per host and respected for our user agent
  (USER_AGENT); a missing one (4xx) allows everything, an unreachable one (5xx, error)
  allows nothing (RFC 9309);
- one GET at a time per host within this process;
- no JavaScript: the result is the bytes, the final URL and the headers. Parsing is
  the caller's job;
- a caller that knows its hosts says so (`only_hosts`): https to those alone, each redirect
  checked too. Only such a caller may send `headers` of its own (an API key), so they
  can't reach another host; they are left out of every repr;
- a caller whose page must stay on one website says so (`stay_on`): the first address and
  each redirect are on those hosts, http or https, or the fetch is refused (OtherHost);
- a POST, a PUT or a DELETE (`post`, `put`, `delete`: a provider's API) is only for a caller
  that knows its hosts: no robots.txt, and a redirect is answered as it is, never followed,
  so its body goes nowhere else; nor does it wait for another request to the same host.
  `never_connected` tells a failure that certainly sent nothing.

Tests inject `resolver` (host -> list of IP strings) and `transport`
(TransportRequest -> TransportResponse); the defaults come from the settings
TAKEONE_FETCH_RESOLVER / TAKEONE_FETCH_TRANSPORT, which the test settings point at
NoNetwork stand-ins.
"""

from __future__ import annotations

import ipaddress
import re
import socket
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from urllib.parse import quote, urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import certifi
import idna
import urllib3
from django.conf import settings
from django.utils.module_loading import import_string

USER_AGENT = "take.one-site-import/1.0 (+https://take.one/bot)"
ROBOTS_AGENT = "take.one-site-import"

DEFAULT_MAX_BYTES = 2 * 1024 * 1024
DEFAULT_CONNECT_TIMEOUT = 5.0
DEFAULT_TOTAL_TIMEOUT = 15.0
DEFAULT_MAX_REDIRECTS = 5
ROBOTS_MAX_BYTES = 512 * 1024
_ALLOWED_PORTS = {80, 443}
_REDIRECTS = {301, 302, 303, 307, 308}
_CHUNK = 64 * 1024


# --- errors ---------------------------------------------------------------------------


class FetchError(Exception):
    """The page could not be fetched. `reason` is a short code for logs and callers."""

    reason = "error"


class Blocked(FetchError):
    """The address is not one we may fetch (scheme, port, private or own host)."""

    reason = "blocked"


class OtherHost(Blocked):
    """The address, or a redirect, isn't on the hosts the fetch must stay on."""

    reason = "other_host"


class NotResolved(FetchError):
    """The host's name gave no address: nothing was sent."""

    reason = "not_resolved"


class TooLarge(FetchError):
    reason = "too_large"


class TimedOut(FetchError):
    reason = "timeout"


class TooManyRedirects(FetchError):
    reason = "redirects"


class DisallowedByRobots(FetchError):
    reason = "robots"


class PageLimitReached(FetchError):
    reason = "page_limit"


# --- transport interface --------------------------------------------------------------


@dataclass(frozen=True)
class TransportRequest:
    scheme: str
    host: str  # ASCII host name: the Host header and the TLS server name
    ip: str  # the vetted address to connect to
    port: int
    target: str  # path and query, e.g. "/a?b=1"
    headers: dict[str, str] = field(repr=False)  # may hold a caller's key
    connect_timeout: float
    read_timeout: float
    # Seconds left for the whole exchange (connect, TLS, headers, body): the transport
    # must give up by then, however slowly the server sends.
    total_timeout: float | None = None
    method: str = "GET"
    body: bytes | None = field(default=None, repr=False)  # a POST's; may hold personal data


@dataclass
class TransportResponse:
    status: int
    headers: dict[str, str]
    chunks: Iterable[bytes]
    close: Callable[[], None] | None = None


@dataclass(frozen=True)
class FetchResult:
    url: str  # the final URL, after redirects
    status: int
    headers: dict[str, str]  # lower-case names
    content: bytes


# --- defaults -------------------------------------------------------------------------


def system_resolver(host: str) -> list[str]:
    """Every address the system resolver gives for `host` (A and AAAA)."""
    infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(info[4][0] for info in infos))


class _Watchdog:
    """Shuts the connection's socket down when the total time is up. A socket timeout
    only bounds each read, so a server sending one byte at a time could otherwise hold
    the fetch (and the host's lock) open for as long as it likes; a shut-down socket
    makes the blocked read (TLS, headers or body) return at once."""

    def __init__(self, seconds: float):
        self.fired = False
        self._lock = threading.Lock()
        self._sockets: list[socket.socket] = []
        self._timer = threading.Timer(max(0.0, seconds), self._fire)
        self._timer.daemon = True
        self._timer.start()

    def watch(self, sock: socket.socket) -> None:
        with self._lock:
            self._sockets.append(sock)
            if self.fired:
                _shut(sock)

    def _fire(self) -> None:
        with self._lock:
            self.fired = True
            for sock in self._sockets:
                _shut(sock)

    def cancel(self) -> None:
        self._timer.cancel()


def _shut(sock: socket.socket) -> None:
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


def _watched(connection_cls, watchdog: _Watchdog):
    class Watched(connection_cls):
        def _new_conn(self):
            sock = super()._new_conn()
            watchdog.watch(sock)
            return sock

    return Watched


def _transport_error(e: Exception, watchdog: _Watchdog) -> FetchError:
    if watchdog.fired or isinstance(e, urllib3.exceptions.TimeoutError | TimeoutError):
        return TimedOut("took too long")
    return FetchError(str(e))


class Urllib3Transport:
    """Connects to the vetted IP; TLS uses the original host name for SNI and for the
    certificate check (urllib3's server_hostname / assert_hostname). A watchdog ends the
    exchange at `total_timeout`."""

    def __call__(self, request: TransportRequest) -> TransportResponse:
        total = request.total_timeout
        watchdog = _Watchdog(request.read_timeout if total is None else total)
        try:
            return self._open(request, watchdog)
        except BaseException:
            watchdog.cancel()
            raise

    def _open(self, request: TransportRequest, watchdog: _Watchdog) -> TransportResponse:
        timeout = urllib3.Timeout(connect=request.connect_timeout, read=request.read_timeout)
        common = {"timeout": timeout, "retries": False, "maxsize": 1, "block": False}
        if request.scheme == "https":
            pool = urllib3.HTTPSConnectionPool(
                request.ip,
                request.port,
                server_hostname=request.host,
                assert_hostname=request.host,
                cert_reqs="CERT_REQUIRED",
                ca_certs=certifi.where(),
                **common,
            )
        else:
            pool = urllib3.HTTPConnectionPool(request.ip, request.port, **common)
        if hasattr(pool, "ConnectionCls"):
            pool.ConnectionCls = _watched(pool.ConnectionCls, watchdog)
        try:
            response = pool.urlopen(
                request.method,
                request.target,
                body=request.body,
                headers={**request.headers, "Host": request.host},
                redirect=False,
                retries=False,
                preload_content=False,
                decode_content=True,
                assert_same_host=False,
            )
        except (urllib3.exceptions.HTTPError, OSError) as e:
            raise _transport_error(e, watchdog) from e
        if watchdog.fired:  # a cut-off header block can parse as a complete one
            response.release_conn()
            raise TimedOut("took too long")

        def close():
            watchdog.cancel()
            response.release_conn()

        return TransportResponse(
            status=response.status,
            headers=dict(response.headers),
            chunks=_stream(response, watchdog),
            close=close,
        )


def _stream(response, watchdog: _Watchdog) -> Iterator[bytes]:
    try:
        for chunk in response.stream(_CHUNK, decode_content=True):
            if watchdog.fired:
                raise TimedOut("took too long")
            yield chunk
        if watchdog.fired:  # the shut-down socket ends the body early: not a whole page
            raise TimedOut("took too long")
    except (urllib3.exceptions.HTTPError, OSError) as e:
        raise _transport_error(e, watchdog) from e


def no_network_resolver(host: str) -> list[str]:
    """For tests: any lookup that wasn't faked is an error, never a real query."""
    raise FetchError(f"no network in tests (resolving {host})")


class NoNetworkTransport:
    def __call__(self, request: TransportRequest) -> TransportResponse:
        raise FetchError(f"no network in tests (fetching {request.host})")


def _from_setting(name: str, default: str):
    value = import_string(getattr(settings, name, default) or default)
    return value() if isinstance(value, type) else value


# --- whether a failed request left -------------------------------------------------------------

# Under a transport's failure, these say the connection was never made: nothing was sent.
_NEVER_CONNECTED = (
    urllib3.exceptions.NewConnectionError,  # NameResolutionError is one
    urllib3.exceptions.ConnectTimeoutError,
    ConnectionRefusedError,
    socket.gaierror,
)


def never_connected(error: BaseException) -> bool:
    """Whether a failed fetch certainly sent nothing: refused before (Blocked, OtherHost, a page
    limit, robots.txt), a name without an address, or a connection never made, along the chain of
    causes. False for anything after (a timeout or a cut while it was sent or answered): the other
    side may have taken it. For a provider that counts no repeat once."""
    if isinstance(error, Blocked | NotResolved | PageLimitReached | DisallowedByRobots):
        return True
    seen: BaseException | None = error
    for _ in range(10):  # a few causes deep
        if seen is None:
            return False
        if isinstance(seen, _NEVER_CONNECTED):
            return True
        seen = seen.__cause__ or seen.__context__
    return False


# --- address checks -------------------------------------------------------------------

_NAT64 = (ipaddress.ip_network("64:ff9b::/96"), ipaddress.ip_network("64:ff9b:1::/48"))


def is_public_ip(address: str) -> bool:
    """A globally reachable unicast address, also through IPv6 wrappers of IPv4."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    if ip.version == 6:
        embedded = ip.ipv4_mapped or ip.sixtofour
        if embedded is None and ip.teredo:
            embedded = ip.teredo[1]
        if embedded is None and any(ip in net for net in _NAT64):
            embedded = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        if embedded is not None and not is_public_ip(str(embedded)):
            return False
        if ip.is_site_local:  # fec0::/10, deprecated but still routed inside some networks
            return False
    return ip.is_global and not ip.is_multicast and not ip.is_reserved


def _blocked_networks():
    networks = []
    for value in getattr(settings, "TAKEONE_FETCH_BLOCKED_IPS", []):
        try:
            networks.append(ipaddress.ip_network(value.strip(), strict=False))
        except ValueError:
            continue
    return networks


def is_allowed_ip(address: str) -> bool:
    """Public, and none of our own servers' addresses (TAKEONE_FETCH_BLOCKED_IPS)."""
    if not is_public_ip(address):
        return False
    ip = ipaddress.ip_address(address)
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return not any(ip.version == net.version and ip in net for net in _blocked_networks())


_NUMERIC_HOST = re.compile(r"[0-9a-fx.]+")


def _numeric_ipv4(host: str) -> str | None:
    """`host` as an IPv4 address if the C resolver would read it as one, else None."""
    if not _NUMERIC_HOST.fullmatch(host):
        return None
    try:
        return socket.inet_ntoa(socket.inet_aton(host))
    except OSError:
        return None


def _own_hosts() -> tuple[list[str], list[str]]:
    """(exact names, domains whose subdomains are also ours)."""
    base = settings.TAKEONE_BASE_DOMAIN.lower().rstrip(".")
    exact = [h.lower().rstrip(".") for h in settings.TAKEONE_PLATFORM_HOSTS]
    extra = [h.lower().rstrip(".") for h in getattr(settings, "TAKEONE_FETCH_BLOCKED_HOSTS", [])]
    return exact, [base, *extra, "localhost"]


def is_own_host(host: str) -> bool:
    host = host.lower().rstrip(".")
    exact, domains = _own_hosts()
    return host in exact or any(host == d or host.endswith("." + d) for d in domains)


def ascii_host(host: str) -> str:
    """The host name as ASCII (IDNA, lower case, no trailing dot). Raises Blocked."""
    host = host.strip().rstrip(".").lower()
    if not host:
        raise Blocked("no host")
    if re.fullmatch(r"[a-z0-9._-]+", host):
        return host
    try:
        return idna.encode(host, uts46=True).decode("ascii")
    except idna.IDNAError as e:
        raise Blocked(f"invalid host name: {e}") from e


@dataclass(frozen=True)
class Target:
    scheme: str
    host: str  # ASCII
    port: int
    target: str  # path + query
    literal_ip: str | None  # the host was an IP address

    @property
    def url(self) -> str:
        default = 443 if self.scheme == "https" else 80
        host = f"[{self.host}]" if ":" in self.host else self.host
        port = "" if self.port == default else f":{self.port}"
        return f"{self.scheme}://{host}{port}{self.target}"

    @property
    def origin_key(self) -> tuple[str, str, int]:
        return (self.scheme, self.host, self.port)


def parse_target(url: str) -> Target:
    """Check the shape of `url` (scheme, port, host) without any lookup. Raises Blocked."""
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError as e:
        raise Blocked(f"invalid address: {e}") from e
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise Blocked("only http and https addresses")
    if "@" in parts.netloc:
        raise Blocked("no user name or password in the address")
    if port is None:
        port = 443 if scheme == "https" else 80
    if port not in _ALLOWED_PORTS:
        raise Blocked("only ports 80 and 443")
    raw_host = parts.hostname or ""
    if not raw_host:
        raise Blocked("no host")

    literal = None
    if ":" in raw_host:  # bracketed IPv6 (urlsplit removed the brackets)
        try:
            literal = str(ipaddress.IPv6Address(raw_host.split("%")[0]))
        except ValueError as e:
            raise Blocked("invalid IPv6 address") from e
        host = literal
    else:
        host = ascii_host(raw_host)
        numeric = _numeric_ipv4(host)
        if numeric is not None:
            try:
                literal = str(ipaddress.IPv4Address(host))
            except ValueError as e:
                # Decimal, hex, octal or short forms: never fetched, whatever they mean.
                raise Blocked("write IP addresses as four decimal numbers") from e
    if literal is not None and not is_allowed_ip(literal):
        raise Blocked("not a public address")
    if literal is None and is_own_host(host):
        raise Blocked("take.one's own addresses can't be fetched")

    path = quote(parts.path or "/", safe="/%:@!$&'()*+,;=-._~")
    query = quote(parts.query, safe="/%:@!$&'()*+,;=-._~?") if parts.query else ""
    return Target(scheme, host, port, path + (f"?{query}" if query else ""), literal)


# --- one request at a time per host (this process) -------------------------------------

_HOST_LOCKS = [threading.Lock() for _ in range(64)]


def _host_lock(host: str) -> threading.Lock:
    return _HOST_LOCKS[hash(host) % len(_HOST_LOCKS)]


# --- the fetcher ----------------------------------------------------------------------


@dataclass
class _Budget:
    deadline: float
    clock: Callable[[], float]

    def remaining(self) -> float:
        left = self.deadline - self.clock()
        if left <= 0:
            raise TimedOut("took too long")
        return left


@dataclass
class Fetcher:
    """Fetch pages safely. One Fetcher per job: it remembers each host's DNS answer and
    robots.txt, and counts pages against `max_pages`."""

    resolver: Callable[[str], list[str]] | None = None
    transport: Callable[[TransportRequest], TransportResponse] | None = None
    max_bytes: int = DEFAULT_MAX_BYTES
    connect_timeout: float = DEFAULT_CONNECT_TIMEOUT
    total_timeout: float = DEFAULT_TOTAL_TIMEOUT
    max_redirects: int = DEFAULT_MAX_REDIRECTS
    max_pages: int | None = None
    respect_robots: bool = True
    user_agent: str = USER_AGENT
    only_hosts: frozenset[str] | None = None
    stay_on: frozenset[str] | None = None
    headers: dict[str, str] = field(default_factory=dict, repr=False)
    clock: Callable[[], float] = time.monotonic
    pages_fetched: int = 0
    _addresses: dict[str, str] = field(default_factory=dict, repr=False)
    _robots: dict[tuple, RobotFileParser] = field(default_factory=dict, repr=False)

    def __post_init__(self):
        if self.headers and not self.only_hosts:
            raise ValueError("headers of your own need only_hosts")
        if self.resolver is None:
            self.resolver = _from_setting(
                "TAKEONE_FETCH_RESOLVER", "takeone_core.fetch.system_resolver"
            )
        if self.transport is None:
            self.transport = _from_setting(
                "TAKEONE_FETCH_TRANSPORT", "takeone_core.fetch.Urllib3Transport"
            )

    # -- public

    def fetch(self, url: str, *, sink=None) -> FetchResult:
        """GET `url`, following up to `max_redirects` vetted redirects. With `sink` (a
        writable binary file), the final body is written to it chunk by chunk, still
        within `max_bytes`, and the result's `content` is empty."""
        if self.max_pages is not None and self.pages_fetched >= self.max_pages:
            raise PageLimitReached(f"at most {self.max_pages} pages")
        self.pages_fetched += 1
        budget = _Budget(self.clock() + self.total_timeout, self.clock)
        return self._get(url, budget, self.max_bytes, robots=self.respect_robots, sink=sink)

    def post(self, url: str, body: bytes) -> FetchResult:
        """POST `body` to `url`, one of `only_hosts` (ValueError for a fetcher without them).
        No robots.txt, and a redirect is the answer, never followed."""
        return self._with_body("POST", url, body)

    def put(self, url: str, body: bytes = b"") -> FetchResult:
        """PUT `body` to `url`, as `post` does (a provider's API: "check my domain now")."""
        return self._with_body("PUT", url, body)

    def delete(self, url: str) -> FetchResult:
        """DELETE `url`, as `post` does (a provider's API: "stop calling this webhook")."""
        return self._with_body("DELETE", url, b"")

    def _with_body(self, method: str, url: str, body: bytes) -> FetchResult:
        if not self.only_hosts:
            raise ValueError(f"a {method} needs only_hosts")
        if self.max_pages is not None and self.pages_fetched >= self.max_pages:
            raise PageLimitReached(f"at most {self.max_pages} pages")
        self.pages_fetched += 1
        budget = _Budget(self.clock() + self.total_timeout, self.clock)
        target = parse_target(url)
        self._expected(target)
        status, headers, content = self._request(
            target, budget, self.max_bytes, method=method, payload=body
        )
        return FetchResult(target.url, status, headers, content)

    # -- internals

    def _get(
        self, url: str, budget: _Budget, max_bytes: int, *, robots: bool, sink=None
    ) -> FetchResult:
        target = parse_target(url)
        for hop in range(self.max_redirects + 1):
            self._expected(target)
            self._address(target)  # vetted before anything, robots.txt included
            if robots and not self._allowed(target, budget):
                raise DisallowedByRobots(f"robots.txt disallows {target.url}")
            status, headers, body = self._request(target, budget, max_bytes, sink)
            location = headers.get("location")
            if status not in _REDIRECTS or not location:
                return FetchResult(target.url, status, headers, body)
            if hop == self.max_redirects:
                break
            following = parse_target(urljoin(target.url, location))
            if target.scheme == "https" and following.scheme == "http":
                raise Blocked("no redirects from https to plain http")
            target = following
        raise TooManyRedirects(f"more than {self.max_redirects} redirects")

    def _expected(self, target: Target) -> None:
        if self.stay_on is not None and target.host not in self.stay_on:
            raise OtherHost("not on the website this fetch is for")
        if self.only_hosts is None:
            return
        if (target.scheme, target.port) != ("https", 443) or target.host not in self.only_hosts:
            raise Blocked("not one of the hosts this fetch is for")

    def _address(self, target: Target) -> str:
        if target.literal_ip is not None:
            return target.literal_ip
        if target.host in self._addresses:
            return self._addresses[target.host]
        try:
            answers = list(self.resolver(target.host))
        except FetchError:
            raise
        except Exception as e:  # noqa: BLE001 - any resolver failure is a fetch error
            raise NotResolved(f"could not resolve {target.host}") from e
        if not answers:
            raise NotResolved(f"no address for {target.host}")
        if not all(is_allowed_ip(a) for a in answers):
            raise Blocked(f"{target.host} has a non-public address")
        self._addresses[target.host] = answers[0]
        return answers[0]

    def _request(
        self,
        target: Target,
        budget: _Budget,
        max_bytes: int,
        sink=None,
        *,
        method: str = "GET",
        payload: bytes | None = None,
    ):
        ip = self._address(target)
        request = TransportRequest(
            scheme=target.scheme,
            host=target.host,
            ip=ip,
            port=target.port,
            target=target.target,
            headers={
                "User-Agent": self.user_agent,
                "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.5",
                "Accept-Encoding": "identity",
                **self.headers,
            },
            connect_timeout=min(self.connect_timeout, budget.remaining()),
            read_timeout=budget.remaining(),
            total_timeout=budget.remaining(),
            method=method,
            body=payload,
        )
        # One request at a time per host is politeness to a website; a POST goes to an API of
        # a caller's named hosts, which takes many at once.
        lock = _host_lock(target.host) if method == "GET" else None
        if lock is not None and not lock.acquire(timeout=budget.remaining()):
            raise TimedOut("another fetch of this host took too long")
        try:
            try:
                response = self.transport(request)
            except FetchError:
                raise
            except TimeoutError as e:
                raise TimedOut(str(e)) from e
            except Exception as e:  # noqa: BLE001 - connection errors of any transport
                raise FetchError(f"could not fetch {target.url}: {e}") from e
            try:
                headers = {k.lower(): v for k, v in response.headers.items()}
                self._check_length(headers, max_bytes)
                final = sink is not None and not (
                    response.status in _REDIRECTS and headers.get("location")
                )
                body = self._read(response.chunks, budget, max_bytes, sink if final else None)
            finally:
                if response.close is not None:
                    response.close()
        finally:
            if lock is not None:
                lock.release()
        return response.status, headers, body

    @staticmethod
    def _check_length(headers: dict[str, str], max_bytes: int) -> None:
        length = headers.get("content-length", "")
        if length.strip().isdigit() and int(length) > max_bytes:
            raise TooLarge(f"larger than {max_bytes} bytes")

    @staticmethod
    def _read(chunks: Iterable[bytes], budget: _Budget, max_bytes: int, sink=None) -> bytes:
        body = bytearray()
        size = 0
        try:
            for chunk in chunks:
                size += len(chunk)
                if size > max_bytes:
                    raise TooLarge(f"larger than {max_bytes} bytes")
                if sink is not None:
                    sink.write(chunk)
                else:
                    body += chunk
                budget.remaining()
        except FetchError:
            raise
        except TimeoutError as e:
            raise TimedOut(str(e)) from e
        except Exception as e:  # noqa: BLE001
            raise FetchError(f"reading failed: {e}") from e
        return bytes(body)

    def _allowed(self, target: Target, budget: _Budget) -> bool:
        key = target.origin_key
        if key not in self._robots:
            self._robots[key] = self._read_robots(target, budget)
        return self._robots[key].can_fetch(ROBOTS_AGENT, target.url)

    def _read_robots(self, target: Target, budget: _Budget) -> RobotFileParser:
        parser = RobotFileParser()
        robots_url = Target(target.scheme, target.host, target.port, "/robots.txt", None).url
        try:
            result = self._get(robots_url, budget, ROBOTS_MAX_BYTES, robots=False)
        except TimedOut:
            raise
        except FetchError:
            parser.disallow_all = True  # unreachable: assume nothing is allowed
            parser.modified()
            return parser
        if 200 <= result.status < 300:
            parser.parse(result.content.decode("utf-8", "replace").splitlines())
        elif 400 <= result.status < 500:
            parser.parse([])  # no robots.txt: everything is allowed
        else:
            parser.disallow_all = True
            parser.modified()
        return parser
