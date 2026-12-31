# -*- encoding: utf-8 -*-
import unittest
from unittest import mock

from kinto.core.cornice import util


class CurrentServiceTest(unittest.TestCase):
    def test_current_service_returns_the_service_for_existing_patterns(self):
        request = mock.MagicMock()
        request.matched_route.pattern = "/buckets"
        request.registry.cornice_services = {"/buckets": mock.sentinel.service}

        self.assertEqual(util.current_service(request), mock.sentinel.service)

    def test_current_service_returns_none_for_unexisting_patterns(self):
        request = mock.MagicMock()
        request.matched_route.pattern = "/unexisting"
        request.registry.cornice_services = {}

        self.assertEqual(util.current_service(request), None)


class ContentTypeMatchingTest(unittest.TestCase):
    def test_content_type_matches_is_case_insensitive(self):
        request = mock.Mock(content_type="Application/JSON")
        self.assertTrue(util.content_type_matches(request, ["application/json"]))
        self.assertTrue(util.content_type_matches(request, ["APPLICATION/JSON"]))
        self.assertFalse(util.content_type_matches(request, ["text/plain"]))

    def test_content_type_predicate_is_case_insensitive(self):
        predicate = util.ContentTypePredicate("application/json", config=None)
        request = mock.Mock(content_type="Application/JSON")
        self.assertTrue(predicate(None, request))
        self.assertFalse(predicate(None, mock.Mock(content_type="text/plain")))
