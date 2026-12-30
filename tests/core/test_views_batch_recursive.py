import unittest
from unittest import mock

from kinto.core.views.batch import post_batch


class BatchRecursiveCheckTest(unittest.TestCase):
    def _make_request(self, subrequest_path):
        request = mock.Mock()
        request.path = "/v1/batch"
        request.registry.settings = {"batch_max_requests": 25}
        request.log_context.return_value = {}
        request.follow_subrequest.return_value = (
            mock.Mock(),
            mock.Mock(path=subrequest_path, method="GET"),
        )
        request.validated = {"body": {"requests": [{"path": subrequest_path}]}}
        return request

    def test_allows_subrequest_whose_resource_path_contains_batch(self):
        for path in (
            "/buckets/b1/collections/batch/records",
            "/buckets/b1/collections/c1/records/batch-1",
            "/buckets/b1/collections/c1/records/batch",
        ):
            with self.subTest(path=path):
                request = self._make_request(path)
                result = post_batch(request)
                request.errors.add.assert_not_called()
                self.assertEqual(len(result["responses"]), 1)

    def test_rejects_recursive_batch_endpoint_variants(self):
        for path in ("/batch", "/batch/", "/v1/batch", "/v1/batch/", "/v1/batch?foo=bar"):
            with self.subTest(path=path):
                request = self._make_request(path)
                result = post_batch(request)
                self.assertIsNone(result)
                request.errors.add.assert_called_once_with(
                    "body", "requests", "Recursive call on /batch endpoint is forbidden."
                )
