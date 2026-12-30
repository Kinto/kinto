import unittest
from unittest import mock

from kinto.core.storage import _HEART_PARENT_ID, _HEARTBEAT_RESOURCE_NAME, heartbeat


class StorageHeartbeatReadonlyTest(unittest.TestCase):
    def test_readonly_heartbeat_calls_list_all_instead_of_deprecated_get_all(self):
        backend = mock.Mock()
        request = mock.Mock()
        request.registry.settings = {"readonly": "true"}

        ping = heartbeat(backend)
        self.assertTrue(ping(request))

        backend.list_all.assert_called_once_with(
            resource_name=_HEARTBEAT_RESOURCE_NAME, parent_id=_HEART_PARENT_ID
        )
        backend.get_all.assert_not_called()
