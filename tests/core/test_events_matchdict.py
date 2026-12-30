import unittest
from unittest import mock

from kinto.core.events import ACTIONS, notify_resource_event


class NotifyResourceEventResourceDataTest(unittest.TestCase):
    def _make_request(self):
        request = mock.Mock()
        request.bound_data = {}
        request.matchdict = {"id": "b1"}
        request.path = "/v1/buckets/b1"
        request.prefixed_userid = "basicauth:alice"
        request.current_resource_name = "bucket"
        return request

    def test_resource_data_without_id_does_not_raise_key_error(self):
        request = self._make_request()
        resource_data = {"bucket_id": "b1", "collection_id": "c1"}

        notify_resource_event(
            request,
            parent_id="/buckets/b1",
            timestamp=1,
            data={"id": "r1"},
            action=ACTIONS.CREATE,
            resource_name="record",
            resource_data=resource_data,
        )

        event = next(iter(request.bound_data["resource_events"].event_dict.values()))
        payload = event[0]
        self.assertEqual(payload["bucket_id"], "b1")
        self.assertEqual(payload["collection_id"], "c1")
        self.assertNotIn("record_id", payload)

    def test_does_not_mutate_caller_resource_data_with_id(self):
        request = self._make_request()
        resource_data = {"bucket_id": "b1", "id": "r1"}

        notify_resource_event(
            request,
            parent_id="/buckets/b1",
            timestamp=2,
            data={"id": "r1"},
            action=ACTIONS.CREATE,
            resource_name="record",
            resource_data=resource_data,
        )

        self.assertEqual(resource_data, {"bucket_id": "b1", "id": "r1"})
        event = next(iter(request.bound_data["resource_events"].event_dict.values()))
        self.assertEqual(event[0]["record_id"], "r1")
