import unittest
from unittest.mock import MagicMock

from kinto.core.cornice.cors import get_cors_preflight_view


class _DummyErrors(list):
    def add(self, location, name, description):
        self.append((location, name, description))


class TestCorsPreflightAllowedHeaders(unittest.TestCase):
    def _run_preflight(self, *, expose_all, supported, requested):
        service = MagicMock()
        service.cors_supported_headers_for.return_value = set(supported)
        service.cors_supported_methods = ["GET", "POST"]
        service.cors_expose_all_headers = expose_all
        service.cors_max_age_for.return_value = None

        request = MagicMock()
        request.headers = {
            "Origin": "https://example.com",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": requested,
        }
        request.errors = _DummyErrors()
        request.response = MagicMock()
        request.response.headers = {}

        get_cors_preflight_view(service)(request)
        allow_headers = set(
            filter(None, request.response.headers["Access-Control-Allow-Headers"].split(","))
        )
        return request.errors, allow_headers

    def test_disallowed_headers_are_not_echoed_in_allow_headers(self):
        errors, allow_headers = self._run_preflight(
            expose_all=False,
            supported={"Content-Type"},
            requested="Content-Type, X-Forbidden",
        )
        self.assertEqual(
            errors,
            [("header", "Access-Control-Request-Headers", 'Header "X-Forbidden" not allowed')],
        )
        self.assertIn("Content-Type", allow_headers)
        self.assertNotIn("X-Forbidden", allow_headers)

    def test_allowed_headers_case_insensitive_match_preserved(self):
        errors, allow_headers = self._run_preflight(
            expose_all=False,
            supported={"Content-Type"},
            requested="content-type",
        )
        self.assertEqual(errors, [])
        self.assertIn("Content-Type", allow_headers)
        self.assertIn("content-type", allow_headers)

    def test_expose_all_headers_allows_requested_headers(self):
        errors, allow_headers = self._run_preflight(
            expose_all=True,
            supported={"Content-Type"},
            requested="X-Custom",
        )
        self.assertEqual(errors, [])
        self.assertEqual(allow_headers, {"Content-Type", "X-Custom"})
