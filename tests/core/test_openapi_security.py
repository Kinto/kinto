import unittest
from unittest import mock

from kinto.core.openapi import OpenAPI


class OpenAPIDefaultSecurityTest(unittest.TestCase):
    def _make_openapi(self):
        request = mock.Mock()
        request.registry.settings = {"project_name": "Kinto", "http_api_version": "1.22"}
        api = OpenAPI([], request)
        api.security_roles = {"basicauth": []}
        return api

    def test_empty_definitions_defaults_to_security_roles(self):
        api = self._make_openapi()
        service = mock.Mock()
        service.definitions = []

        self.assertEqual(api.default_security(service, "GET"), [{"basicauth": []}])

    def test_unmatched_method_does_not_reuse_last_definition_args(self):
        api = self._make_openapi()
        service = mock.Mock()
        service.definitions = [("GET", mock.Mock(), {"permission": "__no_permission_required__"})]

        self.assertEqual(api.default_security(service, "GET"), [])
        self.assertEqual(api.default_security(service, "POST"), [{"basicauth": []}])
