import types
import unittest
from unittest import mock

from kinto.core.views.openapi import openapi_view


class OpenAPIViewCacheIsolationTest(unittest.TestCase):
    def test_caches_spec_per_registry_not_globally(self):
        introspector = mock.Mock()
        introspector.get.return_value = None
        req1 = mock.Mock(host="app1.example.com")
        req1.registry = types.SimpleNamespace(
            settings={"project_name": "App One", "http_api_version": "1.0"},
            introspector=introspector,
        )
        req2 = mock.Mock(host="app2.example.com")
        req2.registry = types.SimpleNamespace(
            settings={"project_name": "App Two", "http_api_version": "1.0"},
            introspector=introspector,
        )

        spec1 = openapi_view(req1)
        spec2 = openapi_view(req2)

        self.assertEqual(spec1["info"]["title"], "App One")
        self.assertEqual(spec2["info"]["title"], "App Two")
        # Memoized on the same registry.
        self.assertIs(openapi_view(req1), spec1)
        self.assertIs(openapi_view(req2), spec2)
