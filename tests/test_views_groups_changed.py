import unittest
from unittest import mock

from kinto.views.groups import on_groups_changed


class GroupsChangedSubscriberTest(unittest.TestCase):
    def test_handles_old_none_without_attribute_error(self):
        event = mock.Mock()
        event.payload = {"bucket_id": "b1"}
        event.impacted_objects = [{"new": {"id": "g1", "members": ["u1"]}, "old": None}]

        on_groups_changed(event)

        event.request.registry.permission.add_user_principal.assert_called_once_with(
            "u1", "/buckets/b1/groups/g1"
        )
        event.request.registry.permission.remove_user_principal.assert_not_called()
