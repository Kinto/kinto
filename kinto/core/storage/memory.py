import numbers
import operator
import re
from collections import abc, defaultdict
from collections.abc import Iterator
from typing import Any

from kinto.core import utils
from kinto.core.decorators import deprecate_kwargs, synchronized
from kinto.core.storage import (
    DEFAULT_DELETED_FIELD,
    DEFAULT_ID_FIELD,
    DEFAULT_MODIFIED_FIELD,
    MISSING,
    Filter,
    KintoObject,
    Sort,
    StorageBase,
    exceptions,
    generators,
)
from kinto.core.utils import COMPARISON, find_nested_value, json


def tree() -> defaultdict:
    return defaultdict(tree)


class MemoryBasedStorage(StorageBase):
    """Abstract storage class, providing basic operations and
    methods for in-memory implementations of sorting and filtering.
    """

    json = json

    def initialize_schema(self, dry_run: bool = False) -> None:
        # Nothing to do.
        pass

    def strip_deleted_object(
        self,
        resource_name: str,
        parent_id: str,
        obj: KintoObject,
        id_field: str = DEFAULT_ID_FIELD,
        modified_field: str = DEFAULT_MODIFIED_FIELD,
        deleted_field: str = DEFAULT_DELETED_FIELD,
    ) -> KintoObject:
        """Strip the object of all its fields expect id and timestamp,
        and set the deletion field value (e.g deleted=True)
        """
        deleted = {}
        deleted[id_field] = obj[id_field]
        deleted[modified_field] = obj[modified_field]
        deleted[deleted_field] = True
        return deleted

    def set_object_timestamp(
        self,
        resource_name: str,
        parent_id: str,
        obj: KintoObject,
        modified_field: str = DEFAULT_MODIFIED_FIELD,
        last_modified: int | None = None,
    ) -> KintoObject:
        timestamp = self.bump_and_store_timestamp(
            resource_name, parent_id, obj, modified_field, last_modified=last_modified
        )
        obj[modified_field] = timestamp
        return obj

    def extract_object_set(
        self,
        objects: list[KintoObject],
        filters: list[Filter] | None,
        sorting: list[Sort] | None,
        include_deleted: bool = False,
        id_field: str = DEFAULT_ID_FIELD,
        deleted_field: str = DEFAULT_DELETED_FIELD,
        pagination_rules: list[list[Filter]] | None = None,
        limit: int | None = None,
    ) -> tuple[list[KintoObject], int]:
        """Take the list of objects and handle filtering, sorting and
        pagination.

        """
        return extract_object_set(
            objects,
            filters=filters,
            sorting=sorting,
            include_deleted=include_deleted,
            id_field=id_field,
            deleted_field=deleted_field,
            pagination_rules=pagination_rules,
            limit=limit,
        )

    def bump_timestamp(
        self,
        resource_timestamp: int,
        obj: KintoObject | None,
        modified_field: str | None,
        last_modified: int | None,
    ) -> tuple[int, int]:
        """Timestamp are base on current millisecond.

        .. note ::

            Here it is assumed that if requests from the same user burst in,
            the time will slide into the future. It is not problematic since
            the timestamp notion is opaque, and behaves like a revision number.
        """
        is_specified = obj is not None and modified_field in obj or last_modified is not None
        if is_specified:
            # If there is a timestamp in the new object, try to use it.
            if last_modified is not None:
                current = last_modified
            else:
                # `is_specified` guarantees `obj` holds `modified_field` here.
                current = obj[modified_field]  # ty: ignore[not-subscriptable, invalid-argument-type]

            # If it is equal to current resource timestamp, bump it.
            if current == resource_timestamp:
                resource_timestamp += 1
                current = resource_timestamp
            # If it is superior (future), use it as new resource timestamp.
            elif current > resource_timestamp:
                resource_timestamp = current
            # Else (past), do nothing.

        else:
            # Not specified, use a new one.
            current = utils.msec_time()
            # If two ops in the same msec, bump it.
            if current <= resource_timestamp:
                current = resource_timestamp + 1
            resource_timestamp = current
        return current, resource_timestamp

    def bump_and_store_timestamp(
        self,
        resource_name: str,
        parent_id: str,
        obj: KintoObject | None = None,
        modified_field: str | None = None,
        last_modified: int | None = None,
    ) -> int:
        """Use the bump_timestamp to get its next value and store the resource_timestamp."""
        raise NotImplementedError


class Storage(MemoryBasedStorage):
    """Storage backend implementation in memory.

    Useful for development or testing purposes, but stored data is lost after
    each server restart.

    Enable in configuration::

        kinto.storage_backend = kinto.core.storage.memory
    """

    def __init__(self, *args, readonly: bool = False, **kwargs):
        super().__init__(*args, **kwargs)
        self.readonly = readonly
        self.flush()

    def flush(self) -> None:
        self._store = tree()
        self._cemetery = tree()
        self._timestamps = defaultdict(dict)

    @synchronized
    def resource_timestamp(self, resource_name: str, parent_id: str) -> int:
        ts = self._timestamps[parent_id].get(resource_name)
        if ts is not None:
            return ts
        if self.readonly:
            error_msg = "Cannot initialize empty resource timestamp when running in readonly."
            raise exceptions.ReadonlyError(message=error_msg)
        return self.bump_and_store_timestamp(resource_name, parent_id)

    @synchronized
    def all_resources_timestamps(self, resource_name: str) -> dict[str, int]:
        return {k: v[resource_name] for k, v in self._timestamps.items() if resource_name in v}

    def bump_and_store_timestamp(
        self,
        resource_name: str,
        parent_id: str,
        obj: KintoObject | None = None,
        modified_field: str | None = None,
        last_modified: int | None = None,
    ) -> int:
        """Use the bump_timestamp to get its next value and store the resource_timestamp."""
        current_resource_timestamp = self._timestamps[parent_id].get(resource_name, 0)

        current, resource_timestamp = self.bump_timestamp(
            current_resource_timestamp, obj, modified_field, last_modified
        )
        self._timestamps[parent_id][resource_name] = resource_timestamp

        return current

    @deprecate_kwargs({"collection_id": "resource_name", "record": "obj"})
    @synchronized
    def create(
        self,
        resource_name: str,
        parent_id: str,
        obj: KintoObject,
        id_generator: generators.Generator | None = None,
        id_field: str = DEFAULT_ID_FIELD,
        modified_field: str = DEFAULT_MODIFIED_FIELD,
    ) -> KintoObject:
        id_generator = id_generator or self.id_generator

        # This is very inefficient, but memory storage is not used in production.
        # The serialization provides the necessary consistency with other
        # backends implementation, and the deserialization creates a deep
        # copy of the passed object.
        obj = json.loads(json.dumps(obj))

        if id_field in obj:
            # Raise unicity error if object with same id already exists.
            try:
                existing = self.get(resource_name, parent_id, obj[id_field])
                raise exceptions.UnicityError(id_field, existing)
            except exceptions.ObjectNotFoundError:
                pass
        else:
            obj[id_field] = id_generator()

        self.set_object_timestamp(resource_name, parent_id, obj, modified_field=modified_field)
        _id = obj[id_field]
        self._store[parent_id][resource_name][_id] = obj
        self._cemetery[parent_id][resource_name].pop(_id, None)
        return obj

    @deprecate_kwargs({"collection_id": "resource_name"})
    @synchronized
    def get(
        self,
        resource_name: str,
        parent_id: str,
        object_id: str,
        id_field: str = DEFAULT_ID_FIELD,
        modified_field: str = DEFAULT_MODIFIED_FIELD,
    ) -> KintoObject:
        objects = self._store[parent_id][resource_name]
        if object_id not in objects:
            raise exceptions.ObjectNotFoundError(object_id)
        return {**objects[object_id]}

    @deprecate_kwargs({"collection_id": "resource_name", "record": "obj"})
    @synchronized
    def update(
        self,
        resource_name: str,
        parent_id: str,
        object_id: str,
        obj: KintoObject,
        id_field: str = DEFAULT_ID_FIELD,
        modified_field: str = DEFAULT_MODIFIED_FIELD,
    ) -> KintoObject:
        # This is very inefficient, but memory storage is not used in production.
        # The serialization provides the necessary consistency with other
        # backends implementation, and the deserialization creates a deep
        # copy of the passed object.
        obj = json.loads(json.dumps(obj))

        obj[id_field] = object_id

        self.set_object_timestamp(resource_name, parent_id, obj, modified_field=modified_field)
        self._store[parent_id][resource_name][object_id] = obj
        self._cemetery[parent_id][resource_name].pop(object_id, None)
        return obj

    @deprecate_kwargs({"collection_id": "resource_name"})
    @synchronized
    def delete(
        self,
        resource_name: str,
        parent_id: str,
        object_id: str,
        id_field: str = DEFAULT_ID_FIELD,
        with_deleted: bool = True,
        modified_field: str = DEFAULT_MODIFIED_FIELD,
        deleted_field: str = DEFAULT_DELETED_FIELD,
        last_modified: int | None = None,
    ) -> KintoObject:
        existing = self.get(resource_name, parent_id, object_id)
        # Need to delete the last_modified field of the object.
        del existing[modified_field]

        self.set_object_timestamp(
            resource_name,
            parent_id,
            existing,
            modified_field=modified_field,
            last_modified=last_modified,
        )
        existing = self.strip_deleted_object(resource_name, parent_id, existing)

        # Add to deleted items, remove from store.
        if with_deleted:
            deleted = {**existing}
            self._cemetery[parent_id][resource_name][object_id] = deleted
        self._store[parent_id][resource_name].pop(object_id)
        return existing

    @deprecate_kwargs({"collection_id": "resource_name"})
    @synchronized
    def purge_deleted(
        self,
        resource_name: str,
        parent_id: str,
        before: int | None = None,
        max_retained: int | None = None,
        id_field: str = DEFAULT_ID_FIELD,
        modified_field: str = DEFAULT_MODIFIED_FIELD,
        force_commit: bool = False,
    ) -> int:
        if max_retained is not None and before is not None:
            raise ValueError("`before` and `max_retained` are exclusive arguments. Pick one.")

        parent_id_match = re.compile(parent_id.replace("*", ".*"))

        timestamps_by_parent_id = {
            pid: resources
            for pid, resources in self._timestamps.items()
            if parent_id_match.match(pid)
        }
        if resource_name is not None:
            for pid in timestamps_by_parent_id:
                self._timestamps[pid].pop(resource_name, None)
        else:
            for pid in timestamps_by_parent_id:
                self._timestamps.pop(pid, None)

        num_deleted = 0
        tombstones_by_parent_id = {
            pid: resources
            for pid, resources in self._cemetery.items()
            if parent_id_match.match(pid)
        }
        for pid, resources in tombstones_by_parent_id.items():
            if resource_name is not None:
                if resource_name not in resources:
                    continue
                resources = {resource_name: resources[resource_name]}
            for resource, resource_objects in resources.items():
                if before is None:
                    if max_retained is None:
                        kept = {}
                    else:
                        kept = {
                            key: value
                            for i, (key, value) in enumerate(
                                sorted(
                                    resource_objects.items(),
                                    key=lambda i: i[1]["last_modified"],
                                    reverse=True,
                                )
                            )
                            if i < max_retained
                        }
                else:
                    kept = {
                        key: value
                        for key, value in resource_objects.items()
                        if value[modified_field] >= before
                    }
                self._cemetery[pid][resource] = kept
                num_deleted += len(resource_objects) - len(kept)
        return num_deleted

    @synchronized
    def list_all(
        self,
        resource_name: str,
        parent_id: str,
        filters: list[Filter] | None = None,
        sorting: list[Sort] | None = None,
        pagination_rules: list[list[Filter]] | None = None,
        limit: int | None = None,
        include_deleted: bool = False,
        id_field: str = DEFAULT_ID_FIELD,
        modified_field: str = DEFAULT_MODIFIED_FIELD,
        deleted_field: str = DEFAULT_DELETED_FIELD,
    ) -> list[KintoObject]:
        objects = _get_objects_by_parent_id(self._store, parent_id, resource_name)

        objects, _ = self.extract_object_set(
            objects=objects,
            filters=filters,
            sorting=None,
            id_field=id_field,
            deleted_field=deleted_field,
        )
        deleted = []
        if include_deleted:
            deleted = _get_objects_by_parent_id(self._cemetery, parent_id, resource_name)

        objects, _ = self.extract_object_set(
            objects=objects + deleted,
            filters=filters,
            sorting=sorting,
            id_field=id_field,
            deleted_field=deleted_field,
            pagination_rules=pagination_rules,
            limit=limit,
        )
        return objects

    @synchronized
    def count_all(
        self,
        resource_name: str,
        parent_id: str,
        filters: list[Filter] | None = None,
        include_deleted: bool = False,
        id_field: str = DEFAULT_ID_FIELD,
        modified_field: str = DEFAULT_MODIFIED_FIELD,
        deleted_field: str = DEFAULT_DELETED_FIELD,
    ) -> int:
        objects = _get_objects_by_parent_id(self._store, parent_id, resource_name)
        if include_deleted:
            objects += _get_objects_by_parent_id(self._cemetery, parent_id, resource_name)

        _, count = self.extract_object_set(
            objects=objects,
            filters=filters,
            sorting=None,
            include_deleted=include_deleted,
            id_field=id_field,
            deleted_field=deleted_field,
        )
        return count

    @deprecate_kwargs({"collection_id": "resource_name"})
    @synchronized
    def delete_all(
        self,
        resource_name: str,
        parent_id: str,
        filters: list[Filter] | None = None,
        sorting: list[Sort] | None = None,
        pagination_rules: list[list[Filter]] | None = None,
        limit: int | None = None,
        id_field: str = DEFAULT_ID_FIELD,
        with_deleted: bool = True,
        modified_field: str = DEFAULT_MODIFIED_FIELD,
        deleted_field: str = DEFAULT_DELETED_FIELD,
    ) -> list[KintoObject]:
        objects = _get_objects_by_parent_id(self._store, parent_id, resource_name, with_meta=True)
        objects, count = self.extract_object_set(
            objects=objects,
            filters=filters,
            sorting=sorting,
            pagination_rules=pagination_rules,
            limit=limit,
            id_field=id_field,
            deleted_field=deleted_field,
        )

        deleted = [
            self.delete(
                r.pop("__resource_name__"),
                r.pop("__parent_id__"),
                r[id_field],
                id_field=id_field,
                with_deleted=with_deleted,
                modified_field=modified_field,
                deleted_field=deleted_field,
            )
            for r in objects
        ]
        return deleted

    @synchronized
    def trim_objects(
        self,
        resource_name: str,
        parent_id: str,
        filters: list,
        max_objects: int,
        id_field: str = DEFAULT_ID_FIELD,
        modified_field: str = DEFAULT_MODIFIED_FIELD,
    ) -> int:
        objects = _get_objects_by_parent_id(self._store, parent_id, resource_name, with_meta=True)
        objects, _ = self.extract_object_set(
            objects=objects,
            filters=filters,
            sorting=[Sort(modified_field, -1)],
            id_field=id_field,
            deleted_field=DEFAULT_DELETED_FIELD,
        )

        to_delete = objects[max_objects:]
        for r in to_delete:
            self.delete(
                resource_name,
                parent_id,
                r[id_field],
                id_field=id_field,
                modified_field=modified_field,
            )
        return len(to_delete)


def extract_object_set(
    objects: list[KintoObject],
    filters: list[Filter] | None,
    sorting: list[Sort] | None,
    pagination_rules: list[list[Filter]] | None = None,
    limit: int | None = None,
    include_deleted: bool = False,
    id_field: str = DEFAULT_ID_FIELD,
    deleted_field: str = DEFAULT_DELETED_FIELD,
) -> tuple[list[KintoObject], int]:
    """Apply filters, sorting, limit, and pagination rules to the list of
    `objects`.

    """
    filtered = list(apply_filters(objects, filters or []))
    total_objects = len(filtered)

    if pagination_rules:
        paginated = []
        for rule in pagination_rules:
            values = apply_filters(filtered, rule)
            paginated.extend(values)
    else:
        paginated = filtered

    sorted_ = apply_sorting(paginated, sorting or [])

    if not include_deleted:
        filtered_deleted = len([r for r in sorted_ if r.get(deleted_field) is True])
        total_objects -= filtered_deleted

    if limit is not None:
        sorted_ = list(sorted_)[:limit]

    return sorted_, total_objects


def canonical_json(obj: Any) -> str:
    # We just a predictable serialization so that we just compare strings.
    return json.dumps(obj, sort_keys=True)


def apply_filters(objects: list[KintoObject], filters: list[Filter]) -> Iterator[KintoObject]:
    """Filter the specified objects, using basic iteration."""

    def contains_filtering(object_value: Any, search_term: Any) -> bool:
        if object_value == MISSING:
            return False
        try:
            search_set = set([canonical_json(v) for v in search_term])
            object_value_set = set([canonical_json(v) for v in object_value])
        except TypeError:
            return False
        return object_value_set.intersection(search_set) == search_set

    def contains_any_filtering(object_value: Any, search_term: Any) -> Any:
        if object_value == MISSING:
            return False
        try:
            search_set = set([canonical_json(v) for v in search_term])
            object_value_set = set([canonical_json(v) for v in object_value])
        except TypeError:
            return False
        return object_value_set.intersection(search_set)

    operators = {
        COMPARISON.LT: operator.lt,
        COMPARISON.MAX: operator.le,
        COMPARISON.EQ: operator.eq,
        COMPARISON.NOT: operator.ne,
        COMPARISON.MIN: operator.ge,
        COMPARISON.GT: operator.gt,
        COMPARISON.IN: operator.contains,
        COMPARISON.EXCLUDE: lambda x, y: not operator.contains(x, y),
        COMPARISON.LIKE: lambda x, y: re.search(y, x, re.IGNORECASE),
        COMPARISON.CONTAINS: contains_filtering,
        COMPARISON.CONTAINS_ANY: contains_any_filtering,
    }
    for obj in objects:
        matches = True
        for f in filters:
            right = f.value
            if f.field == DEFAULT_ID_FIELD:
                if isinstance(right, int):
                    right = str(right)

            left = find_nested_value(obj, f.field, MISSING)

            if f.operator in (COMPARISON.IN, COMPARISON.EXCLUDE):
                right, left = left, right
            elif f.operator == COMPARISON.LIKE:
                # Add implicit start/end wildchars if none is specified.
                if "*" not in right:
                    right = f"*{right}*"
                right = "^" + ".*".join(re.escape(part) for part in right.split("*")) + "$"
            elif f.operator in (
                COMPARISON.LT,
                COMPARISON.MAX,
                COMPARISON.EQ,
                COMPARISON.NOT,
                COMPARISON.MIN,
                COMPARISON.GT,
            ):
                left = schwartzian_transform(left)
                right = schwartzian_transform(right)

            if f.operator == COMPARISON.HAS:
                matches = matches and (left != MISSING if f.value else left == MISSING)
            else:
                matches = matches and operators[f.operator](left, right)
        if matches:
            yield obj


def schwartzian_transform(value: Any) -> tuple[int, Any]:
    """Decorate a value with a tag that enforces the Postgres sort order.

    The sort order, per https://www.postgresql.org/docs/9.6/static/datatype-json.html, is:

    Object > Array > Boolean > Number > String > Null

    Note that there are more interesting rules for comparing objects
    and arrays but we probably don't need to be that compatible.

    MISSING represents what would be a SQL NULL, which is "bigger"
    than everything else.
    """
    if value is None:
        return (0, value)
    if isinstance(value, str):
        return (1, value)
    if isinstance(value, bool):
        # This has to be before Number, because bools are a subclass
        # of int :(
        return (3, value)
    if isinstance(value, numbers.Number):
        return (2, value)
    if isinstance(value, abc.Sequence):
        return (4, value)
    if isinstance(value, abc.Mapping):
        return (5, value)
    if value is MISSING:
        return (6, value)
    raise ValueError(f"Unknown value: {value}")  # pragma: no cover


def apply_sorting(objects: list[KintoObject], sorting: list[Sort]) -> list[KintoObject]:
    """Sort the specified objects, using cumulative python sorting."""
    result = list(objects)

    if not result:
        return result

    def column(obj: KintoObject, name: str) -> tuple[int, Any]:
        return schwartzian_transform(find_nested_value(obj, name, default=MISSING))

    for sort in reversed(sorting):
        result = sorted(result, key=lambda r: column(r, sort.field), reverse=(sort.direction < 0))

    return result


def _get_objects_by_parent_id(
    store: dict[str, Any], parent_id: str, resource_name: str | None, with_meta: bool = False
) -> list[KintoObject]:
    parent_id_match = re.compile(f"^{parent_id.replace('*', '.*')}$")
    by_parent_id = {
        pid: resources for pid, resources in store.items() if parent_id_match.match(pid)
    }
    objects = []
    for pid, resources in by_parent_id.items():
        if resource_name is not None:
            resources = {resource_name: resources[resource_name]}
        for resource, colobjects in resources.items():
            for r in colobjects.values():
                if with_meta:
                    objects.append(dict(__resource_name__=resource, __parent_id__=pid, **r))
                else:
                    objects.append(r)
    return objects


def load_from_config(config) -> Storage:
    return Storage()
