import unittest
from unittest import mock

from kinto.core.cornice.validators import _marshmallow


class MarshmallowLocationValidatorTest(unittest.TestCase):
    def test_chained_location_validators_preserve_validated_fields(self):
        class FakeField:
            def __init__(self, *args, **kwargs):
                pass

        marshmallow_stub = mock.MagicMock()
        marshmallow_stub.fields.Field = FakeField
        marshmallow_stub.schema.SchemaMeta = type
        marshmallow_stub.Schema = object
        marshmallow_stub.utils.EXCLUDE = "exclude"
        marshmallow_stub.ValidationError = ValueError

        class DummySchema:
            pass

        request = mock.Mock()
        request.validated = {"existing": "value"}

        def fake_validator(req, schema, deserializer=None, **kwargs):
            if "body" in schema.__dict__:
                req.validated["body"] = {"title": "hello"}
            elif "querystring" in schema.__dict__:
                req.validated["querystring"] = {"limit": 5}

        with (
            mock.patch.dict(
                "sys.modules",
                {
                    "marshmallow": marshmallow_stub,
                    "marshmallow.schema": marshmallow_stub.schema,
                    "marshmallow.utils": marshmallow_stub.utils,
                },
            ),
            mock.patch.object(_marshmallow, "validator", side_effect=fake_validator),
        ):
            _marshmallow.body_validator(request, schema=DummySchema)
            _marshmallow.querystring_validator(request, schema=DummySchema)

        self.assertEqual(
            request.validated,
            {"existing": "value", "title": "hello", "limit": 5},
        )
