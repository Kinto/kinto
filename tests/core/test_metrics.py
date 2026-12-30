import unittest
from unittest import mock

from pyramid.config import Configurator

from kinto.core import metrics


class TestedClass:
    attribute = 3.14

    def test_method(self):
        pass

    def _private_method(self):
        pass


class WatchExecutionTimeTest(unittest.TestCase):
    def setUp(self):
        self.test_object = TestedClass()
        self.mocked = mock.MagicMock()
        metrics.watch_execution_time(self.mocked, self.test_object, prefix="test")

    def test_public_methods_generates_statsd_calls(self):
        self.test_object.test_method()
        self.mocked.timer.assert_called_with(
            "test.testedclass.seconds", labels=[("method", "test_method")]
        )

    def test_private_methods_does_not_generates_statsd_calls(self):
        self.test_object._private_method()
        self.assertFalse(self.mocked().timer.called)

    def test_empty_prefix_omits_leading_dot(self):
        obj = TestedClass()
        mocked = mock.MagicMock()
        metrics.watch_execution_time(mocked, obj)
        obj.test_method()
        mocked.timer.assert_called_with(
            "testedclass.seconds", labels=[("method", "test_method")]
        )


class ListenerWithTimerTest(unittest.TestCase):
    def setUp(self):
        self.config = Configurator()
        self.func = lambda x: x  # noqa: E731

    def test_without_metrics_service(self):
        wrapped = metrics.listener_with_timer(self.config, "key", self.func)

        self.assertEqual(wrapped(42), 42)  # does not raise

    def test_without_metrics_attribute_on_registry(self):
        config = mock.Mock(registry=object())
        wrapped = metrics.listener_with_timer(config, "key", self.func)

        self.assertEqual(wrapped(42), 42)  # does not raise

    def test_with_metrics_service(self):
        self.config.registry.registerUtility(mock.MagicMock(), metrics.IMetricsService)  # ty: ignore[missing-union-attribute]
        wrapped = metrics.listener_with_timer(self.config, "key", self.func)

        self.assertEqual(wrapped(42), 42)
        self.config.registry.metrics.timer.assert_called_with("key.seconds")  # ty: ignore[missing-union-attribute]
