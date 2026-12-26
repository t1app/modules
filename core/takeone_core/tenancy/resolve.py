from django.http.request import split_domain_port


def normalize_host(host: str) -> str:
    """Lowercase, strip the port and a trailing dot. Malformed hosts become ""."""
    domain, _port = split_domain_port(host)
    return domain
