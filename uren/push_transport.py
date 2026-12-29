"""Pinned HTTPS transport for an explicit set of browser push providers."""

import http.client
import io
import ipaddress
import queue
import socket
import ssl
import threading
import time
from urllib.parse import urlsplit


PROVIDERS = {
    "fcm.googleapis.com": ("/fcm/send/", "/wp/"),
    "updates.push.services.mozilla.com": ("/wpush/v2/",),
    "web.push.apple.com": ("/",),
}


def validate_endpoint(endpoint):
    # Een app uit de App Store of Play Store meldt zich aan met een FCM-token
    # (uren/push_native.py) in plaats van een webpush-adres.
    if isinstance(endpoint, str) and endpoint.startswith("fcm:"):
        from .push_native import validate

        return "fcm", validate(endpoint)
    if not isinstance(endpoint, str) or len(endpoint) > 500 or any(ord(c) < 33 or ord(c) > 126 for c in endpoint):
        raise ValueError("Ongeldig pushadres.")
    parsed = urlsplit(endpoint)
    host = parsed.hostname
    if (parsed.scheme != "https" or host not in PROVIDERS or parsed.port not in (None, 443)
            or parsed.username or parsed.password or parsed.fragment or parsed.query
            or not any(parsed.path.startswith(prefix) and len(parsed.path) > len(prefix) for prefix in PROVIDERS[host])):
        raise ValueError("Onbekende pushdienst of ongeldig pushadres.")
    return host, parsed.path


def resolve_public(host, timeout):
    # Resolver timeout is bounded independently of socket/TLS timeouts. A daemon
    # resolver cannot keep the worker process alive when shutdown is requested.
    result = queue.Queue(maxsize=1)
    def resolve():
        try:
            result.put(socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM))
        except OSError as exc:
            result.put(exc)
    threading.Thread(target=resolve, daemon=True).start()
    try:
        addresses = result.get(timeout=timeout)
    except queue.Empty as exc:
        raise TimeoutError("Push DNS timeout") from exc
    if isinstance(addresses, OSError):
        raise addresses
    ips = list(dict.fromkeys(item[4][0] for item in addresses))
    if not ips or any(not ipaddress.ip_address(ip).is_global for ip in ips):
        raise ValueError("Push DNS verwijst naar een niet-publiek adres.")
    return ips[0]


def _remaining(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("Push delivery deadline expired")
    return remaining


class _DeadlineReader(io.RawIOBase):
    def __init__(self, sock, deadline):
        self.sock = sock
        self.deadline = deadline

    def readable(self):
        return True

    def readinto(self, buffer):
        self.sock.settimeout(_remaining(self.deadline))
        return self.sock.recv_into(buffer)


class _DeadlineSocket:
    def __init__(self, sock, deadline):
        self.sock = sock
        self.deadline = deadline

    def sendall(self, data):
        self.sock.settimeout(_remaining(self.deadline))
        return self.sock.sendall(data)

    def makefile(self, mode):
        if mode != "rb":
            raise ValueError("Only response reading is supported")
        # Check remaining wall time at *every* underlying read. A drip-fed
        # response cannot restart a full socket timeout for each header byte.
        return io.BufferedReader(_DeadlineReader(self.sock, self.deadline))

    def close(self):
        self.sock.close()


class PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host, address, timeout):
        super().__init__(host, timeout=timeout, context=ssl.create_default_context())
        self.address = address
        self.deadline = time.monotonic() + timeout

    def connect(self):
        raw = socket.create_connection((self.address, 443), timeout=_remaining(self.deadline))
        try:
            raw.settimeout(_remaining(self.deadline))
            tls = self._context.wrap_socket(raw, server_hostname=self.host)
            self.sock = _DeadlineSocket(tls, self.deadline)
        except Exception:
            raw.close()
            raise


def deliver(endpoint, headers, timeout=2):
    deadline = time.monotonic() + timeout
    host, path = validate_endpoint(endpoint)
    address = resolve_public(host, timeout)
    connection = PinnedHTTPSConnection(host, address, _remaining(deadline))
    try:
        connection.request("POST", path, body=b"", headers=headers)
        # No response body and no redirect handling: even a provider's redirect
        # cannot send VAPID credentials or requests to a second destination.
        return connection.getresponse().status
    finally:
        connection.close()
