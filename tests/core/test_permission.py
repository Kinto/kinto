import unittest
from unittest import mock

import pytest

from kinto.core.permission import PermissionBase
from kinto.core.permission import memory as memory_backend
from kinto.core.permission import postgresql as postgresql_backend
from kinto.core.permission.testing import PermissionTest
from kinto.core.testing import skip_if_no_postgresql
from kinto.core.utils import sqlalchemy


class PermissionBaseTest(unittest.TestCase):
    def setUp(self):
        self.permission = PermissionBase()

    def test_mandatory_overrides(self):
        calls = [
            (self.permission.initialize_schema,),
            (self.permission.flush,),
            (self.permission.add_user_principal, "", ""),
            (self.permission.remove_user_principal, "", ""),
            (self.permission.remove_principal, ""),
            (self.permission.get_user_principals, ""),
            (self.permission.add_principal_to_ace, "", "", ""),
            (self.permission.remove_principal_from_ace, "", "", ""),
            (self.permission.get_object_permission_principals, "", ""),
            (self.permission.get_objects_permissions, ""),
            (self.permission.replace_object_permissions, "", {}),
            (self.permission.delete_object_permissions, ""),
            (self.permission.get_accessible_objects, [], ""),
            (self.permission.get_authorized_principals, []),
        ]
        for callable_, *args in calls:
            self.assertRaises(NotImplementedError, callable_, *args)


class MemoryPermissionTest(PermissionTest, unittest.TestCase):
    backend = memory_backend

    def test_backend_error_is_raised_anywhere(self):
        pass

    def test_ping_returns_false_if_unavailable(self):
        pass

    def test_ping_logs_error_if_unavailable(self):
        pass

    def test_delete_object_permissions_overlapping_patterns(self):
        self.permission.add_principal_to_ace("/buckets/a", "read", "alice")
        self.permission.add_principal_to_ace("/buckets/a/collections/c", "read", "alice")
        self.permission.delete_object_permissions("/buckets/a", "/buckets/*")
        self.assertEqual(
            self.permission.get_object_permission_principals("/buckets/a", "read"),
            set(),
        )
        self.assertEqual(
            self.permission.get_object_permission_principals("/buckets/a/collections/c", "read"),
            set(),
        )

    def test_delete_object_permissions_ignores_user_principals(self):
        self.permission.add_user_principal("/buckets/a", "admins")
        self.permission.add_principal_to_ace("/buckets/a", "read", "alice")
        self.permission.delete_object_permissions("/buckets/a")
        self.assertEqual(self.permission.get_user_principals("/buckets/a"), {"admins"})
        self.assertEqual(
            self.permission.get_object_permission_principals("/buckets/a", "read"),
            set(),
        )

    def test_delete_object_permissions_escapes_regex_metacharacters(self):
        self.permission.add_principal_to_ace("/buckets/a.b", "read", "alice")
        self.permission.add_principal_to_ace("/buckets/axb", "read", "bob")
        self.permission.delete_object_permissions("/buckets/a.b")
        self.assertEqual(
            self.permission.get_object_permission_principals("/buckets/a.b", "read"),
            set(),
        )
        self.assertEqual(
            self.permission.get_object_permission_principals("/buckets/axb", "read"),
            {"bob"},
        )

    def test_get_objects_permissions_omits_missing_requested_permissions(self):
        self.permission.add_principal_to_ace("/buckets/a", "read", "alice")
        perms = self.permission.get_objects_permissions(
            ["/buckets/a", "/buckets/missing"], ["read", "write"]
        )
        self.assertEqual(perms, [{"read": {"alice"}}, {}])


@pytest.mark.xdist_group("postgres")
@skip_if_no_postgresql
class PostgreSQLPermissionTest(PermissionTest, unittest.TestCase):
    backend = postgresql_backend
    settings = {
        "permission_backend": "kinto.core.permission.postgresql",
        "permission_pool_size": 10,
        "permission_url": "postgresql://postgres:postgres@localhost:5432/testdb",
    }

    def setUp(self):
        super().setUp()
        self.client_error_patcher = [
            mock.patch.object(
                self.permission.client,
                "session_factory",
                side_effect=sqlalchemy.exc.SQLAlchemyError,
            )
        ]
