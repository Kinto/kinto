import unittest
from unittest import mock

from kinto.plugins.history.views import get_snapshot


class HistorySnapshotTombstoneTest(unittest.TestCase):
    def test_excludes_deleted_history_entry_when_record_was_deleted_before_timestamp(self):
        request = mock.Mock()
        request.matchdict = {"bucket_id": "b1", "collection_id": "c1", "timestamp": "30"}
        request.prefixed_principals = ["basicauth:alice"]
        request.registry.permission.check_permission.return_value = True
        request.registry.storage.list_all.side_effect = [
            [{"id": "r1", "last_modified": 40}],
            [
                {
                    "record_id": "r1",
                    "last_modified": 20,
                    "target": {"data": {"id": "r1", "last_modified": 20, "deleted": True}},
                }
            ],
        ]

        result = get_snapshot(request)
        self.assertEqual(result, {"data": []})
