import unittest
from unittest import mock

from kinto.core.errors import json_error_handler


class FakeErrors(list):
    status = 400


class JsonErrorHandlerTest(unittest.TestCase):
    def test_handles_none_description_without_type_error(self):
        request = mock.Mock()
        request.errors = FakeErrors([{"location": "body", "name": "data", "description": None}])

        response = json_error_handler(request)

        self.assertEqual(response.status, 400)
        self.assertEqual(response.json["message"], "data in body: None")
