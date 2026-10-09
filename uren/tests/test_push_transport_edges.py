"""Het pushtransport praat alleen met een publiek adres van een bekende dienst.

De worker verstuurt pushberichten naar een adres dat de browser van een
vrijwilliger aanlevert. Zonder deze grenzen is dat een manier om de server
verzoeken te laten doen naar het interne netwerk.
"""

import socket
import time
from unittest.mock import Mock, patch

from django.test import SimpleTestCase

from uren.push_transport import PinnedHTTPSConnection, _DeadlineSocket, resolve_public, validate_endpoint


def records(*addresses):
    family = {4: socket.AF_INET, 6: socket.AF_INET6}
    return [(family[6 if ":" in ip else 4], socket.SOCK_STREAM, 6, "", (ip, 443)) for ip in addresses]


class EndpointTests(SimpleTestCase):
    def test_only_a_real_subscription_path_of_a_known_provider_is_accepted(self):
        self.assertEqual(
            validate_endpoint("https://updates.push.services.mozilla.com/wpush/v2/abc"),
            ("updates.push.services.mozilla.com", "/wpush/v2/abc"),
        )
        for url in (
            "https://fcm.googleapis.com/fcm/send/",          # alleen het voorvoegsel
            "https://fcm.googleapis.com/elders/abc",         # ander pad
            "https://fcm.googleapis.com/fcm/send/a?x=1",     # querystring
            "https://fcm.googleapis.com/fcm/send/a b",       # spatie
            "https://fcm.googleapis.com/fcm/send/\x00",      # stuurteken
            "https://fcm.googleapis.com/fcm/send/" + "a" * 500,
            "https://web.push.apple.com.evil.example/x",
            None,
            b"https://fcm.googleapis.com/fcm/send/a",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                validate_endpoint(url)


class ResolveTests(SimpleTestCase):
    def test_one_private_address_among_public_ones_is_enough_to_refuse(self):
        for private in ("10.0.0.5", "169.254.169.254", "::1", "fd00::1", "100.64.0.1"):
            with self.subTest(private=private), \
                    patch("socket.getaddrinfo", return_value=records("8.8.8.8", private)), \
                    self.assertRaisesMessage(ValueError, "niet-publiek"):
                resolve_public("fcm.googleapis.com", 1)

    def test_the_first_public_address_is_pinned(self):
        with patch("socket.getaddrinfo", return_value=records("142.250.1.1", "142.250.1.1", "2a00:1450::1")):
            self.assertEqual(resolve_public("fcm.googleapis.com", 1), "142.250.1.1")

    def test_an_empty_answer_is_refused(self):
        with patch("socket.getaddrinfo", return_value=[]), self.assertRaises(ValueError):
            resolve_public("fcm.googleapis.com", 1)

    def test_a_dns_failure_is_passed_on(self):
        with patch("socket.getaddrinfo", side_effect=socket.gaierror("geen naam")), \
                self.assertRaises(socket.gaierror):
            resolve_public("fcm.googleapis.com", 1)

    def test_a_hanging_resolver_is_cut_off(self):
        def slow(*args, **kwargs):
            time.sleep(1)
            return records("8.8.8.8")

        started = time.monotonic()
        with patch("socket.getaddrinfo", side_effect=slow), self.assertRaises(TimeoutError):
            resolve_public("fcm.googleapis.com", 0.05)
        self.assertLess(time.monotonic() - started, 0.9)


class PinnedConnectionTests(SimpleTestCase):
    def test_it_connects_to_the_pinned_address_but_checks_the_certificate_of_the_host(self):
        raw = Mock()
        connection = PinnedHTTPSConnection("fcm.googleapis.com", "142.250.1.1", 2)
        with patch("uren.push_transport.socket.create_connection", return_value=raw) as create, \
                patch.object(connection, "_context") as context:
            connection.connect()
        self.assertEqual(create.call_args.args[0], ("142.250.1.1", 443))
        context.wrap_socket.assert_called_once_with(raw, server_hostname="fcm.googleapis.com")
        self.assertIsInstance(connection.sock, _DeadlineSocket)

    def test_a_failed_handshake_closes_the_raw_socket(self):
        raw = Mock()
        connection = PinnedHTTPSConnection("fcm.googleapis.com", "142.250.1.1", 2)
        with patch("uren.push_transport.socket.create_connection", return_value=raw), \
                patch.object(connection, "_context") as context:
            context.wrap_socket.side_effect = OSError("certificaat klopt niet")
            with self.assertRaises(OSError):
                connection.connect()
        raw.close.assert_called_once_with()

    def test_the_socket_only_supports_reading_the_response(self):
        wrapped = _DeadlineSocket(Mock(), time.monotonic() + 5)
        with self.assertRaises(ValueError):
            wrapped.makefile("wb")
