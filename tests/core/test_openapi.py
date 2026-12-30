import unittest
from unittest import mock

from kinto.core.cornice.service import get_services
from kinto.core.openapi import OpenAPI

from .support import BaseWebTest


class OpenAPITest(BaseWebTest, unittest.TestCase):
    def setUp(self):
        super(OpenAPITest, self).setUp()
        self.request = mock.MagicMock()
        self.request.registry.settings = self.get_app_settings()
        # Other test modules (e.g. cornice's own tests) register services into
        # the process-global registry. Keep only the services routed by the app
        # being tested, so the generated OpenAPI spec is not polluted.
        routes = self.app.app.registry.introspector.get_category("routes") or []
        app_routes = {intr["introspectable"]["name"] for intr in routes}
        services = [s for s in get_services() if s.name in app_routes]
        self.generator = OpenAPI(services, self.request)
        self.api_doc = self.generator.generate()

    def test_assign_base_path(self):
        self.assertEqual(self.api_doc["basePath"], "/{}".format(self.api_prefix))

    def test_default_security_generator(self):
        self.assertEqual(self.api_doc["paths"]["/"]["get"]["security"], [])
        self.assertEqual(
            self.api_doc["paths"]["/mushrooms"]["get"]["security"], [{"basicauth": []}]
        )

    def test_security_extensions(self):
        method = {
            "type": "oauth2",
            "authorizationUrl": "https://oauth-stable.dev.lcip.org/v1",
            "flow": "implicit",
            "scopes": {"kinto": "Kinto user scope."},
        }

        self.generator.expose_authentication_method("fxa", method)
        api_doc = self.generator.generate()

        self.assertEqual(api_doc["securityDefinitions"]["fxa"], method)
        self.assertCountEqual(
            api_doc["paths"]["/mushrooms"]["get"]["security"],
            [{"basicauth": []}, {"fxa": ["kinto"]}],
        )

    def test_default_tags(self):
        self.assertEqual(self.api_doc["paths"]["/mushrooms"]["get"]["tags"], ["Mushrooms"])
        self.assertEqual(self.api_doc["paths"]["/mushrooms/{id}"]["get"]["tags"], ["Mushrooms"])

    def test_default_operation_ids(self):
        self.assertEqual(
            self.api_doc["paths"]["/mushrooms"]["get"]["operationId"], "get_mushrooms"
        )
        self.assertEqual(
            self.api_doc["paths"]["/mushrooms/{id}"]["get"]["operationId"], "get_mushroom"
        )

    def test_default_security_unmatched_method(self):
        empty_service = mock.MagicMock(definitions=[])
        unmatched_service = mock.MagicMock(
            definitions=[("GET", None, {"permission": "__no_permission_required__"})]
        )
        expected = [
            {name: list(roles)} for name, roles in self.generator.security_roles.items()
        ]
        self.assertEqual(self.generator.default_security(empty_service, "GET"), expected)
        self.assertEqual(self.generator.default_security(unmatched_service, "POST"), expected)
        self.assertEqual(self.generator.default_security(unmatched_service, "GET"), [])
