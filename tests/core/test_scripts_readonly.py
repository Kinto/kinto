import unittest
from unittest import mock

from kinto.core.scripts import migrate
from kinto.core.storage.postgresql import PostgreSQLPluginMigration
from kinto.core.storage.postgresql import Storage as PostgreSQLStorage


class ScriptsMigrateReadonlyTest(unittest.TestCase):
    def test_skips_plugin_migrations_in_readonly_mode(self):
        storage = mock.Mock(spec=PostgreSQLStorage)
        storage.client = mock.Mock()
        permission = mock.Mock()
        cache = mock.Mock()
        migration = mock.Mock(spec=PostgreSQLPluginMigration)

        registry = mock.Mock()
        registry.settings = {"readonly": "true"}
        registry.storage = storage
        registry.permission = permission
        registry.cache = cache
        registry.getUtilitiesFor.return_value = [("myplugin", migration)]

        migrate({"registry": registry}, dry_run=False)

        storage.initialize_schema.assert_not_called()
        permission.initialize_schema.assert_not_called()
        migration.initialize_schema.assert_not_called()
