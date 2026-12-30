import types
import unittest
from unittest import mock

from kinto.core.views.openapi import openapi_view


class OpenAPIViewCacheIsolationTest(unittest.TestCase):
    def test_caches_spec_per_registry_not_globally(self):
        req1 = mock.Mock()
        req1.registry = types.SimpleNamespace(title="App One", introspector=mock.Mock())
        req2 = mock.Mock()
        req2.registry = types.SimpleNamespace(title="App Two", introspector=mock.Mock())

        spec1 = openapi_view(req1)
        spec2 = openapi_view(req2)

        self.assertEqual(spec1["info"]["title"], "App One")
        self.assertEqual(spec2["info"]["title"], "App Two")
        # Memoized on the same registry.
        self.assertIs(openapi_view(req1), spec1)
        self.assertIs(openapi_view(req2), spec2)
