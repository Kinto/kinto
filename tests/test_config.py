import os
import tempfile
import unittest
from configparser import RawConfigParser
from contextlib import chdir
from datetime import datetime, timedelta
from pathlib import Path
from time import strftime
from unittest import mock

from kinto import __version__, config


def plugin_entry_point(name, defaults):
    plugin = mock.Mock()
    plugin.name = name
    plugin.load.return_value = defaults
    return plugin


class ConfigTest(unittest.TestCase):
    def _assertTimestampStringsAlmostEqual(self, s1, s2, delta=timedelta(seconds=1)):
        """Assert that two timestamp strings are almost equal, within a
        specified timedelta.

        :param s1: a string representing a timestamp with the format
            format %a, %d %b %Y %H:%M:%S %z
        :param s2: a string representing a timestamp with the format
            format %a, %d %b %Y %H:%M:%S %z
        :param delta: timedelta, default is 1 second
        :returns: True, if time between s1 and s2 is less than delta.
            False, otherwise.

        """
        s1 = datetime.strptime(s1, "%a, %d %b %Y %H:%M:%S %z")
        s2 = datetime.strptime(s2, "%a, %d %b %Y %H:%M:%S %z")

        return self.assertLessEqual(
            abs(s1 - s2),
            delta,
            f"Delta between {s1} and {s2} is {s1 - s2}. Expected difference "
            f"to be less than or equal to {delta}",
        )

    def test_transpose_parameters_into_template(self):
        self.maxDiff = None
        template = "kinto.tpl"
        with tempfile.NamedTemporaryFile(delete=False) as tmp:
            dest = tmp.name
        self.addCleanup(os.unlink, dest)
        config.render_template(
            template,
            dest,
            host="127.0.0.1",
            secret="secret",
            bucket_id_salt="bucket_id_salt",
            storage_backend="storage_backend",
            cache_backend="cache_backend",
            permission_backend="permission_backend",
            storage_url="storage_url",
            cache_url="cache_url",
            permission_url="permission_url",
            kinto_version="kinto_version",
            config_file_timestamp="config_file_timestamp",
        )

        with open(dest, "r", encoding="utf-8") as d:
            destination_temp = d.read()

        sample_path = os.path.join(os.path.dirname(__file__), "test_configuration/test.ini")
        with open(sample_path, "r", encoding="utf-8") as c:
            sample = c.read()

        self.assertEqual(destination_temp, sample)

    @mock.patch("importlib.metadata.entry_points")
    def test_init_includes_plugin_defaults_as_comments(self, entry_points):
        entry_points.return_value = [
            plugin_entry_point(
                "search",
                {"search.refresh_enabled": False, "kinto.search.index": None, "search.limit": 0},
            ),
            plugin_entry_point("example", {"example.text": "first\r\n[extra]\noption = value"}),
        ]

        with tempfile.TemporaryDirectory() as directory:
            dest = Path(directory) / "kinto.ini"
            config.init(dest, backend="memory", cache_backend="memory")
            content = dest.read_text(encoding="utf-8")

        entry_points.assert_called_once_with(group="kinto.config")
        self.assertIn(
            "\n# example\n"
            "# kinto.example.text = first\n"
            "#     [extra]\n"
            "#     option = value\n\n"
            "# search\n"
            "# kinto.search.index =\n"
            "# kinto.search.limit = 0\n"
            "# kinto.search.refresh_enabled = false\n\n"
            "# Backends",
            content,
        )
        parser = RawConfigParser()
        parser.read_string(content)
        self.assertFalse(parser.has_section("extra"))
        self.assertFalse(parser.has_option("app:main", "kinto.search.limit"))
        self.assertNotIn("search", parser.get("app:main", "kinto.includes"))

    @mock.patch("importlib.metadata.entry_points")
    def test_init_skips_broken_and_empty_plugins(self, entry_points):
        broken = plugin_entry_point("broken", {})
        broken.load.side_effect = ImportError("missing dependency")
        entry_points.return_value = [
            broken,
            plugin_entry_point("empty", {}),
            plugin_entry_point("invalid", "not a mapping"),
            plugin_entry_point("valid", {"valid.enabled": True}),
        ]

        with (
            tempfile.TemporaryDirectory() as directory,
            self.assertLogs(config.logger, "WARNING") as logs,
        ):
            dest = Path(directory) / "kinto.ini"
            config.init(dest, backend="memory", cache_backend="memory")
            content = dest.read_text(encoding="utf-8")

        self.assertIn("broken", logs.output[0])
        self.assertIn("invalid", logs.output[1])
        self.assertNotIn("# empty", content)
        self.assertIn("# kinto.valid.enabled = true", content)

    def test_create_destination_directory(self):
        dest = os.path.join(tempfile.mkdtemp(), "config", "kinto.ini")

        config.render_template(
            "kinto.tpl",
            dest,
            host="127.0.0.1",
            secret="secret",
            bucket_id_salt="bucket_id_salt",
            storage_backend="storage_backend",
            cache_backend="cache_backend",
            permission_backend="permission_backend",
            storage_url="storage_url",
            cache_url="cache_url",
            permission_url="permission_url",
            kinto_version="kinto_version",
            config_file_timestamp="config_file_timestamp",
        )

        self.assertTrue(os.path.exists(dest))

    @mock.patch("kinto.config.render_template")
    def test_hmac_secret_is_text(self, mocked_render_template):
        config.init("kinto.ini", backend="postgresql", cache_backend="postgresql")
        args, kwargs = list(mocked_render_template.call_args)
        self.assertEqual(type(kwargs["secret"]), str)

    @mock.patch("kinto.config.render_template")
    def test_bucket_id_salt_is_text(self, mocked_render_template):
        config.init("kinto.ini", backend="postgresql", cache_backend="postgresql")
        args, kwargs = list(mocked_render_template.call_args)
        self.assertEqual(type(kwargs["bucket_id_salt"]), str)

    @mock.patch("kinto.config.render_template")
    def test_init_postgresql_values(self, mocked_render_template):
        self.maxDiff = None
        config.init("kinto.ini", backend="postgresql", cache_backend="postgresql")

        args, kwargs = list(mocked_render_template.call_args)
        self.assertEqual(args, ("kinto.tpl", "kinto.ini"))

        postgresql_url = "postgresql://postgres:postgres@localhost/postgres"
        self.assertDictEqual(
            kwargs,
            {
                "host": "127.0.0.1",
                "secret": kwargs["secret"],
                "bucket_id_salt": kwargs["bucket_id_salt"],
                "storage_backend": "kinto.core.storage.postgresql",
                "plugin_settings": mock.ANY,
                "cache_backend": "kinto.core.cache.postgresql",
                "permission_backend": "kinto.core.permission.postgresql",
                "storage_url": postgresql_url,
                "cache_url": postgresql_url,
                "permission_url": postgresql_url,
                "kinto_version": __version__,
                "config_file_timestamp": mock.ANY,
            },
        )

        self._assertTimestampStringsAlmostEqual(
            strftime("%a, %d %b %Y %H:%M:%S %z"),  # expected
            kwargs["config_file_timestamp"],  # actual
        )

    @mock.patch("kinto.config.render_template")
    def test_init_postgresql_memcached_values(self, mocked_render_template):
        config.init("kinto.ini", backend="postgresql", cache_backend="memcached")

        args, kwargs = list(mocked_render_template.call_args)
        self.assertEqual(args, ("kinto.tpl", "kinto.ini"))

        postgresql_url = "postgresql://postgres:postgres@localhost/postgres"
        cache_url = "127.0.0.1:11211 127.0.0.2:11211"
        self.assertDictEqual(
            kwargs,
            {
                "host": "127.0.0.1",
                "secret": kwargs["secret"],
                "bucket_id_salt": kwargs["bucket_id_salt"],
                "storage_backend": "kinto.core.storage.postgresql",
                "plugin_settings": mock.ANY,
                "cache_backend": "kinto.core.cache.memcached",
                "permission_backend": "kinto.core.permission.postgresql",
                "storage_url": postgresql_url,
                "cache_url": cache_url,
                "permission_url": postgresql_url,
                "kinto_version": __version__,
                "config_file_timestamp": mock.ANY,
            },
        )

        self._assertTimestampStringsAlmostEqual(
            strftime("%a, %d %b %Y %H:%M:%S %z"),  # expected
            kwargs["config_file_timestamp"],  # actual
        )

    @mock.patch("kinto.config.render_template")
    def test_init_memory_values(self, mocked_render_template):
        with mock.patch("importlib.metadata.entry_points", return_value=[]):
            config.init("kinto.ini", backend="memory", cache_backend="memory")

        args, kwargs = list(mocked_render_template.call_args)
        self.assertEqual(args, ("kinto.tpl", "kinto.ini"))

        self.assertDictEqual(
            kwargs,
            {
                "host": "127.0.0.1",
                "secret": kwargs["secret"],
                "bucket_id_salt": kwargs["bucket_id_salt"],
                "storage_backend": "kinto.core.storage.memory",
                "plugin_settings": "",
                "cache_backend": "kinto.core.cache.memory",
                "permission_backend": "kinto.core.permission.memory",
                "storage_url": "",
                "cache_url": "",
                "permission_url": "",
                "kinto_version": __version__,
                "config_file_timestamp": mock.ANY,
            },
        )

        self._assertTimestampStringsAlmostEqual(
            strftime("%a, %d %b %Y %H:%M:%S %z"),  # expected
            kwargs["config_file_timestamp"],  # actual
        )

    def test_render_template_works_with_file_in_cwd(self):
        temp_path = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(chdir(temp_path))
        config.render_template(
            "kinto.tpl",
            "kinto.ini",
            **{
                "host": "127.0.0.1",
                "secret": "abcd-ceci-est-un-secret",
                "bucket_id_salt": "bucket-id-salt-random",
                "storage_backend": "kinto.core.storage.memory",
                "cache_backend": "kinto.core.cache.memory",
                "permission_backend": "kinto.core.permission.memory",
                "storage_url": "",
                "cache_url": "",
                "permission_url": "",
                "kinto_version": "",
                "config_file_timestamp": "",
            },
        )
        self.assertTrue(os.path.exists(os.path.join(temp_path, "kinto.ini")))
