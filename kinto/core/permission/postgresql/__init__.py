import logging
import os
from collections import OrderedDict
from collections.abc import Iterable
from typing import Any

from pyramid.config import Configurator

from kinto.core.permission import PermissionBase
from kinto.core.storage.postgresql.client import (
    PostgreSQLClient,
    create_from_config,
    like_pattern,
)
from kinto.core.storage.postgresql.migrator import MigratorMixin
from kinto.core.utils import sqlalchemy as sa


logger = logging.getLogger(__name__)

HERE = os.path.dirname(__file__)


class Permission(PermissionBase, MigratorMixin):
    """Permission backend using PostgreSQL.

    Enable in configuration::

        kinto.permission_backend = kinto.core.permission.postgresql

    Database location URI can be customized::

        kinto.permission_url = postgresql://user:pass@db.server.lan:5432/dbname

    Alternatively, username and password could also rely on system user ident
    or even specified in :file:`~/.pgpass` (*see PostgreSQL documentation*).

    .. note::

        Some tables and indices are created when ``kinto migrate`` is run.
        This requires some privileges on the database, or some error will
        be raised.

        **Alternatively**, the schema can be initialized outside the
        python application, using the SQL file located in
        :file:`kinto/core/permission/postgresql/schema.sql`. This allows to
        distinguish schema manipulation privileges from schema usage.


    A connection pool is enabled by default::

        kinto.permission_pool_size = 10
        kinto.permission_maxoverflow = 10
        kinto.permission_max_backlog = -1
        kinto.permission_pool_recycle = -1
        kinto.permission_pool_timeout = 30
        kinto.cache_poolclass =
            kinto.core.storage.postgresql.pool.QueuePoolWithMaxBacklog

    The ``max_backlog``  limits the number of threads that can be in the queue
    waiting for a connection.  Once this limit has been reached, any further
    attempts to acquire a connection will be rejected immediately, instead of
    locking up all threads by keeping them waiting in the queue.

    See `dedicated section in SQLAlchemy documentation
    <http://docs.sqlalchemy.org/en/rel_1_0/core/engines.html>`_
    for default values and behaviour.

    .. note::

        Using a `dedicated connection pool <http://pgpool.net>`_ is still
        recommended to allow load balancing, replication or limit the number
        of connections used in a multi-process deployment.

    :noindex:
    """  # NOQA

    name = "permission"
    schema_version = 2
    schema_file = os.path.join(HERE, "schema.sql")
    migrations_directory = os.path.join(HERE, "migrations")

    def __init__(self, client: PostgreSQLClient, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.client = client

    def initialize_schema(self, dry_run: bool = False) -> None:
        return self.create_or_migrate_schema(dry_run)

    def get_installed_version(self) -> int | None:
        """Return current version of schema or None if not any found.

        Migrations were only added to the permission backend in
        8.1.2. Before this, the permission backend was only the two
        tables ``user_principals`` and ``access_control_entries``. The
        presence of these two tables and absence of a metadata
        table/permission_schema_version is therefore version 1.

        In version 8.1.2, the permission backend added a ``metadata``
        table. If the permission and storage backends point to the
        same database, this will be the same table created by the
        storage backend. This means either backend could create the
        table without the knowledge of the other one. For this reason,
        be careful to handle the case where the metadata table exists
        but no version exists.

        """
        query = "SELECT tablename FROM pg_tables WHERE tablename = 'metadata';"
        with self.client.connect() as conn:
            result = conn.execute(sa.text(query))
            table_exists = result.rowcount > 0

        if table_exists:
            query = """
            SELECT value AS version
              FROM metadata
             WHERE name = 'permission_schema_version'
             ORDER BY LPAD(value, 3, '0') DESC
             LIMIT 1;
            """
            with self.client.connect() as conn:
                result = conn.execute(sa.text(query))
                if result.rowcount > 0:
                    return int(result.fetchone().version)

        # Either the metadata table doesn't exist, or it doesn't have
        # a permission_schema_version row. Many possibilities exist:
        #
        # - Maybe we are migrating from <8.1.2 and the permission
        # backend doesn't have a metadata table.
        #
        # - Maybe we are on a new install and don't have any tables.
        #
        # - Maybe we are on a new install and the storage backend has
        # created the metadata table but we haven't initialized yet.
        #
        # Check if user_principals table exists. If it does, we are
        # migrating from pre-8.1.2 and we are version 1.
        query = """
        SELECT 1
          FROM information_schema.tables
         WHERE table_name = 'user_principals';
        """
        with self.client.connect(readonly=True) as conn:
            result = conn.execute(sa.text(query))
            if result.rowcount > 0:
                return 1

        # Metadata table missing or has no
        # permission_schema_version, and no user_principals table. We
        # need to initialize.
        return None

    def flush(self) -> None:
        query = """
        DELETE FROM user_principals;
        DELETE FROM access_control_entries;
        """
        # Since called outside request (e.g. tests), force commit.
        with self.client.connect(force_commit=True) as conn:
            conn.execute(sa.text(query))
        logger.debug("Flushed PostgreSQL permission tables")

    def add_user_principal(self, user_id: str, principal: str) -> None:
        query = """
        INSERT INTO user_principals (user_id, principal)
        SELECT :user_id, :principal
         WHERE NOT EXISTS (
            SELECT principal
            FROM user_principals
            WHERE user_id = :user_id
              AND principal = :principal
        );"""
        with self.client.connect() as conn:
            conn.execute(sa.text(query), dict(user_id=user_id, principal=principal))

    def remove_user_principal(self, user_id: str, principal: str) -> None:
        query = """
        DELETE FROM user_principals
         WHERE user_id = :user_id
           AND principal = :principal;"""
        with self.client.connect() as conn:
            conn.execute(sa.text(query), dict(user_id=user_id, principal=principal))

    def remove_principal(self, principal: str) -> None:
        query = """
        DELETE FROM user_principals
         WHERE principal = :principal;"""
        with self.client.connect() as conn:
            conn.execute(sa.text(query), dict(principal=principal))

    def get_user_principals(self, user_id: str) -> set[str]:
        query = """
        SELECT principal
          FROM user_principals
         WHERE user_id = :user_id
            OR user_id = 'system.Authenticated';"""
        with self.client.connect(readonly=True) as conn:
            result = conn.execute(sa.text(query), dict(user_id=user_id))
            results = result.fetchall()
        return set([r.principal for r in results])

    def add_principal_to_ace(self, object_id: str, permission: str, principal: str) -> None:
        query = """
        INSERT INTO access_control_entries (object_id, permission, principal)
        SELECT :object_id, :permission, :principal
         WHERE NOT EXISTS (
            SELECT principal
              FROM access_control_entries
             WHERE object_id = :object_id
               AND permission = :permission
               AND principal = :principal
        );"""
        with self.client.connect() as conn:
            conn.execute(
                sa.text(query),
                dict(object_id=object_id, permission=permission, principal=principal),
            )

    def remove_principal_from_ace(self, object_id: str, permission: str, principal: str) -> None:
        query = """
        DELETE FROM access_control_entries
         WHERE object_id = :object_id
           AND permission = :permission
           AND principal = :principal;"""
        with self.client.connect() as conn:
            conn.execute(
                sa.text(query),
                dict(object_id=object_id, permission=permission, principal=principal),
            )

    def get_object_permission_principals(self, object_id: str, permission: str) -> set[str]:
        query = """
        SELECT principal
          FROM access_control_entries
         WHERE object_id = :object_id
           AND permission = :permission;"""
        with self.client.connect(readonly=True) as conn:
            result = conn.execute(sa.text(query), dict(object_id=object_id, permission=permission))
            results = result.fetchall()
        return set([r.principal for r in results])

    def get_authorized_principals(self, bound_permissions: list[tuple[str, str]]) -> set[str]:
        # XXX: this method is not used, except in test suites :(
        if not bound_permissions:
            return set()

        placeholders = {}
        perm_values = []
        for i, (obj, perm) in enumerate(bound_permissions):
            placeholders[f"obj_{i}"] = obj
            placeholders[f"perm_{i}"] = perm
            perm_values.append(f"(:obj_{i}, :perm_{i})")

        query = f"""
        WITH required_perms AS (
          VALUES {",".join(perm_values)}
        )
        SELECT principal
          FROM required_perms JOIN access_control_entries
            ON (object_id = column1 AND permission = column2);
        """
        with self.client.connect(readonly=True) as conn:
            result = conn.execute(sa.text(query), placeholders)
            results = result.fetchall()
        return set([r.principal for r in results])

    def get_accessible_objects(
        self,
        principals: Iterable[str],
        bound_permissions: list[tuple[str, str]] | None = None,
        with_children: bool = True,
    ) -> dict[str, set[str]]:
        principals = tuple(principals)
        if not principals:
            return {}

        placeholders: dict[str, Any] = {}

        if bound_permissions is None:
            # Return all objects on which the specified principals have some
            # permissions.
            # (e.g. permissions endpoint which lists everything)
            query = """
            SELECT object_id, permission
              FROM access_control_entries
             WHERE principal IN :principals
            """
            placeholders["principals"] = tuple(principals)

        elif len(bound_permissions) == 0:
            # If the list of object permissions to filter on is empty, then
            # do not bother querying the backend. The result will be empty.
            # (e.g. root object /buckets)
            return {}
        else:
            principals_values = []
            for i, principal in enumerate(principals):
                placeholders[f"principal_{i}"] = principal
                principals_values.append(f"(:principal_{i})")

            perm_values = []
            for i, (obj, perm) in enumerate(bound_permissions):
                placeholders[f"obj_{i}"] = like_pattern(obj)
                placeholders[f"perm_{i}"] = perm
                perm_values.append("(:obj_{0}, :perm_{0})".format(i))

            if with_children:
                object_id_condition = "object_id LIKE pattern"
            else:
                object_id_condition = (
                    "object_id LIKE pattern AND object_id NOT LIKE pattern || '/%'"
                )
            query = f"""
            WITH required_perms AS (
              VALUES {",".join(perm_values)}
            ),
            user_principals AS (
              VALUES {",".join(principals_values)}
            ),
            potential_objects AS (
              SELECT object_id, permission, required_perms.column1 AS pattern
                FROM access_control_entries
                JOIN user_principals
                  ON (principal = user_principals.column1)
                JOIN required_perms
                  ON (permission = required_perms.column2)
            )
            SELECT object_id, permission
              FROM potential_objects
             WHERE {object_id_condition};
            """

        with self.client.connect(readonly=True) as conn:
            result = conn.execute(sa.text(query), placeholders)
            results = result.fetchall()

        perms_by_id = {}
        for r in results:
            perms_by_id.setdefault(r.object_id, set()).add(r[1])
        return perms_by_id

    def check_permission(
        self, principals: Iterable[str], bound_permissions: list[tuple[str, str]]
    ) -> bool:
        if not bound_permissions:
            return False

        placeholders = {}
        perms_values = []
        for i, (obj, perm) in enumerate(bound_permissions):
            placeholders[f"obj_{i}"] = obj
            placeholders[f"perm_{i}"] = perm
            perms_values.append("(:obj_{0}, :perm_{0})".format(i))

        principals_values = []
        for i, principal in enumerate(principals):
            placeholders[f"principal_{i}"] = principal
            principals_values.append(f"(:principal_{i})")

        query = f"""
        WITH required_perms AS (
          VALUES {",".join(perms_values)}
        ),
        allowed_principals AS (
          SELECT principal
            FROM required_perms JOIN access_control_entries
              ON (object_id = column1 AND permission = column2)
        ),
        required_principals AS (
          VALUES {",".join(principals_values)}
        )
        SELECT COUNT(*) AS matched
          FROM required_principals JOIN allowed_principals
            ON (required_principals.column1 = principal);
        """

        with self.client.connect(readonly=True) as conn:
            result = conn.execute(sa.text(query), placeholders)
            total = result.fetchone()
        return total.matched > 0

    def get_objects_permissions(
        self, objects_ids: list[str], permissions: list[str] | None = None
    ) -> list[dict[str, set[str]]]:
        placeholders: dict[str, Any] = {"object_ids": tuple(objects_ids)}
        query = """
        SELECT object_id, permission, principal
            FROM access_control_entries
           WHERE object_id IN :object_ids
              {permissions_condition};
        """
        safeholders = {"permissions_condition": ""}
        if permissions is not None:
            safeholders["permissions_condition"] = """
              AND permission IN :permissions"""
            placeholders["permissions"] = tuple(permissions)

        query = query.format_map(safeholders)

        with self.client.connect(readonly=True) as conn:
            result = conn.execute(sa.text(query), placeholders)
            rows = result.fetchall()

        groupby_id = OrderedDict()
        for object_id in objects_ids:
            groupby_id[object_id] = {}
        for row in rows:
            object_id, permission, principal = (
                row.object_id,
                row.permission,
                row.principal,
            )
            groupby_id[object_id].setdefault(permission, set()).add(principal)
        return list(groupby_id.values())

    def replace_object_permissions(self, object_id: str, permissions: dict[str, Any]) -> None:
        if not permissions:
            return

        placeholders: dict[str, Any] = {"object_id": object_id}

        new_aces = []
        specified_perms = []
        for i, (perm, principals) in enumerate(permissions.items()):
            placeholders[f"perm_{i}"] = perm
            specified_perms.append(f"(:perm_{i})")
            for principal in set(principals):
                j = len(new_aces)
                placeholders[f"principal_{j}"] = principal
                new_aces.append(f"(:perm_{i}, :principal_{j})")

        if not new_aces:
            query = f"""
            WITH specified_perms AS (
              VALUES {",".join(specified_perms)}
            )
            DELETE FROM access_control_entries
             USING specified_perms
             WHERE object_id = :object_id AND permission = column1
            """

        else:
            query = f"""
            WITH specified_perms AS (
              VALUES {",".join(specified_perms)}
            ),
            delete_specified AS (
              DELETE FROM access_control_entries
               USING specified_perms
               WHERE object_id = :object_id AND permission = column1
               RETURNING object_id
            ),
            affected_object AS (
              SELECT object_id FROM delete_specified
              UNION SELECT :object_id
            ),
            new_aces AS (
              VALUES {",".join(new_aces)}
            )
            INSERT INTO access_control_entries(object_id, permission, principal)
              SELECT DISTINCT d.object_id, n.column1, n.column2
                FROM new_aces AS n, affected_object AS d;
            """

        with self.client.connect() as conn:
            conn.execute(sa.text(query), placeholders)

    def delete_object_permissions(self, *object_id_list: str) -> None:
        if len(object_id_list) == 0:
            return

        object_ids_values = []
        placeholders = {}
        for i, obj_id in enumerate(object_id_list):
            object_ids_values.append(f"(:obj_id_{i})")
            placeholders[f"obj_id_{i}"] = like_pattern(obj_id)

        query = """
        WITH object_ids AS (
          VALUES {object_ids_values}
        )
        DELETE FROM access_control_entries
         USING object_ids
         WHERE object_id LIKE column1;"""

        safeholders = {"object_ids_values": ",".join(object_ids_values)}

        if len(object_id_list) == 1:
            # Optimized version for just one object ID.  This can be
            # done using an index scan on
            # idx_access_control_entries_object_id. The more
            # complicated form above confuses Postgres, which chooses
            # to do a sequential table scan rather than an index scan
            # for each entry in object_ids, even when there's only one
            # entry in object_ids.
            query = """
            DELETE FROM access_control_entries
             WHERE object_id LIKE :obj_id_0;
            """

        query = query.format_map(safeholders)

        with self.client.connect() as conn:
            conn.execute(sa.text(query), placeholders)


def load_from_config(config: Configurator) -> Permission:
    client = create_from_config(config, prefix="permission_")
    return Permission(client=client)
