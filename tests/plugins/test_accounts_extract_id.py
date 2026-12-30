import unittest
from unittest import mock

from kinto.plugins.accounts.views import _extract_posted_body_id


class ExtractPostedBodyIdTest(unittest.TestCase):
    def test_non_mapping_json_body_raises_invalid_instead_of_type_error(self):
        for bad_json in ({"data": None}, {"data": "foo"}, [], None):
            with self.subTest(bad_json=bad_json):
                request = mock.Mock(method="POST", json=bad_json)
                with self.assertRaises(Exception) as ctx:
                    _extract_posted_body_id(request)
                self.assertNotIsInstance(ctx.exception, TypeError)
                self.assertIn("data.id", str(ctx.exception))
