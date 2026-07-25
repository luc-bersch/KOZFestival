from contextvars import ContextVar
from ipaddress import ip_address, ip_network

from django.conf import settings


current_request = ContextVar("current_request", default=None)


def _camera_scanner_allowed(request):
    match = getattr(request, "resolver_match", None)
    user = getattr(request, "user", None)
    return bool(
        match
        and match.url_name == "dashboard"
        and user
        and user.is_authenticated
        and user.is_volunteer
    )


def _allow_scanner_sources(policy):
    directives = []
    worker_directive_found = False
    image_directive_found = False
    for raw_directive in policy.split(";"):
        directive = raw_directive.strip()
        if not directive:
            continue
        if directive.startswith("worker-src "):
            worker_directive_found = True
            values = directive.split()
            if "blob:" not in values:
                values.append("blob:")
            directive = " ".join(values)
        elif directive.startswith("img-src "):
            image_directive_found = True
            values = directive.split()
            if "blob:" not in values:
                values.append("blob:")
            directive = " ".join(values)
        directives.append(directive)
    if not worker_directive_found:
        directives.append("worker-src 'self' blob:")
    if not image_directive_found:
        directives.append("img-src 'self' data: blob:")
    return "; ".join(directives)


class SecurityHeadersMiddleware:
    """Headers not currently supplied by Django's SecurityMiddleware."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        camera_allowed = _camera_scanner_allowed(request)
        content_security_policy = settings.CONTENT_SECURITY_POLICY
        if camera_allowed:
            content_security_policy = _allow_scanner_sources(content_security_policy)
        response["Content-Security-Policy"] = content_security_policy
        response["Permissions-Policy"] = (
            f"camera=({'self' if camera_allowed else ''}), "
            "geolocation=(), microphone=(), payment=(), "
            "usb=(), interest-cohort=()"
        )
        response["Cross-Origin-Resource-Policy"] = "same-origin"
        response["X-Permitted-Cross-Domain-Policies"] = "none"
        return response


class TrustedProxyHeadersMiddleware:
    """Accept forwarded headers only from explicitly configured proxy addresses."""

    forwarded_headers = (
        "HTTP_X_FORWARDED_FOR",
        "HTTP_X_FORWARDED_HOST",
        "HTTP_X_FORWARDED_PORT",
        "HTTP_X_FORWARDED_PROTO",
    )

    def __init__(self, get_response):
        self.get_response = get_response
        self.networks = tuple(
            ip_network(value, strict=False) for value in settings.TRUSTED_PROXY_IPS
        )

    def __call__(self, request):
        trusted = False
        if settings.TRUST_PROXY_HEADERS:
            try:
                remote = ip_address(request.META.get("REMOTE_ADDR", ""))
                trusted = any(remote in network for network in self.networks)
            except ValueError:
                trusted = False
        request.feestbouwers_trusted_proxy = trusted
        if not trusted:
            for header in self.forwarded_headers:
                request.META.pop(header, None)
        return self.get_response(request)


class AuditContextMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        token = current_request.set(request)
        try:
            return self.get_response(request)
        finally:
            current_request.reset(token)


def request_ip(request):
    if getattr(request, "feestbouwers_trusted_proxy", False):
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
        if forwarded:
            # A reverse proxy appends the real peer to any client-supplied
            # values. The final address therefore cannot be forged by the
            # originating client.
            return forwarded.split(",")[-1].strip() or None
    return request.META.get("REMOTE_ADDR") or None
