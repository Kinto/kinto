import unittest
from unittest import mock

from kinto.plugins.history.listener import on_resource_changed


class HistoryListenerExplicitPermissionsTest(unittest.TestCase):
    def test_creates_history_entries_for_all_impacted_objects_without_explicit_permissions(self):
        event = mock.Mock()
        event.payload = {
            "resource_name": "record",
            "user_id": "basicauth:alice",
            "bucket_id": "b1",
            "collection_id": "c1",
            "action": "delete",
        }
        event.impacted_objects = [
            {"new": {"id": "r1"}},
            {"new": {"id": "r2"}},
        ]
        storage = mock.Mock()
        storage.create.side_effect = [{"id": "h1"}, {"id": "h2"}]
        permission = mock.Mock()
        permission.get_objects_permissions.return_value = [{}, {}, {}, {}]
        event.request.registry.storage = storage
        event.request.registry.permission = permission
        event.request.registry.settings = {"explicit_permissions": "false"}

        on_resource_changed(event)

        self.assertEqual(storage.create.call_count, 2)
        created_ids = [call.kwargs["obj"]["record_id"] for call in storage.create.call_args_list]
        self.assertEqual(created_ids, ["r1", "r2"])
        permission.replace_object_permissions.assert_not_called()
