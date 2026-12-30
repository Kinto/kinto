"""This module contains generic schemas used by the core. You should declare schemas that
may be reused across the `kinto.core` here.

.. note:: This module is reserve for generic schemas only.

    - If a schema is resource specific, you should use `kinto.core.resource.schema`.
    - If a schema is view specific, you should declare it on the respective view.
"""

from typing import Any as AnyType

import colander

from kinto.core.utils import msec_time, native_value, strip_whitespace


class TimeStamp(colander.SchemaNode):  # ty: ignore[unsupported-base]
    """Basic integer schema field that can be set to current server timestamp
    in milliseconds if no value is provided.

    .. code-block:: python

        class Book(ResourceSchema):
            added_on = TimeStamp()
            read_on = TimeStamp(auto_now=False, missing=-1)
    """

    schema_type = colander.Integer

    title = "Epoch timestamp"
    """Default field title."""

    auto_now = True
    """Set to current server timestamp (*milliseconds*) if not provided."""

    missing = None
    """Default field value if not provided in object."""

    def deserialize(self, cstruct: AnyType = colander.null) -> AnyType:
        if cstruct is colander.null and self.auto_now:
            cstruct = msec_time()
        return super(TimeStamp, self).deserialize(cstruct)


class URL(colander.SchemaNode):  # ty: ignore[unsupported-base]
    """String field representing a URL, with max length of 2048.
    This is basically a shortcut for string field with
    `~colander:colander.url`.

    .. code-block:: python

        class BookmarkSchema(ResourceSchema):
            url = URL()
    """

    schema_type = colander.String
    validator = colander.All(colander.url, colander.Length(min=1, max=2048))

    def preparer(self, appstruct: AnyType) -> AnyType:
        return strip_whitespace(appstruct)


class Any(colander.SchemaType):
    """Colander type agnostic field."""

    def deserialize(self, node: AnyType, cstruct: AnyType) -> AnyType:
        return cstruct


class HeaderField(colander.SchemaNode):  # ty: ignore[unsupported-base]
    """Basic header field SchemaNode."""

    missing = colander.drop

    def deserialize(self, cstruct: AnyType = colander.null) -> AnyType:
        if isinstance(cstruct, bytes):
            try:
                cstruct = cstruct.decode("utf-8")
            except UnicodeDecodeError:
                raise colander.Invalid(self, msg="Headers should be UTF-8 encoded")
        return super(HeaderField, self).deserialize(cstruct)


class QueryField(colander.SchemaNode):  # ty: ignore[unsupported-base]
    """Basic querystring field SchemaNode."""

    missing = colander.drop

    def deserialize(self, cstruct: AnyType = colander.null) -> AnyType:
        if isinstance(cstruct, str):
            native = native_value(cstruct)
            # Booleans are integers in Python. Leave them as strings, so that
            # integer fields reject them (eg. ``?_since=true``).
            if not isinstance(native, bool):
                cstruct = native
        return super(QueryField, self).deserialize(cstruct)


class FieldList(QueryField):
    """String field representing a list of attributes."""

    schema_type = colander.Sequence
    error_message = "The value should be a list of comma separated attributes"
    missing = colander.drop
    fields = colander.SchemaNode(colander.String(), missing=colander.drop)

    def deserialize(self, cstruct: AnyType = colander.null) -> AnyType:
        if isinstance(cstruct, str):
            cstruct = cstruct.split(",")
        return super(FieldList, self).deserialize(cstruct)


class HeaderQuotedInteger(HeaderField):
    """Integer between "" used in precondition headers."""

    schema_type = colander.String
    error_message = "The value should be integer between double quotes."
    validator = colander.Regex(r'^(?:"[0-9]+"|\*)\Z', msg=error_message)

    def deserialize(self, cstruct: AnyType = colander.null) -> AnyType:
        param = super(HeaderQuotedInteger, self).deserialize(cstruct)
        if param is colander.drop or param == "*":
            return param

        return int(param[1:-1])
