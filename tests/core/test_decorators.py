from unittest import mock

import pytest
from pyramid.httpexceptions import HTTPOk
from pyramid.response import Response

from kinto.core.decorators import cache_forever, deprecate_kwargs


# Tests rely on module-level cached state from cache_forever decorator;
# they must run sequentially in the same worker.
pytestmark = pytest.mark.xdist_group("decorators")


@cache_forever
def demo1(request):
    request.mock()
    return "demo1"


@cache_forever
def demo2(request, name):
    return "demo2: {}".format(name)


@cache_forever
def demo3(request):
    return request.response


def test_cache_forever_decorator_call_the_decorated_function_once():
    request = mock.MagicMock()
    demo1(request)
    demo1(request)
    demo1(request)
    assert request.mock.call_count == 1


def test_cache_forever_doesnt_care_about_arguments():
    request1 = mock.MagicMock()
    request1.response = Response()

    request2 = mock.MagicMock()
    request2.response = Response()

    response1 = demo2(request1, "Henri").text
    response2 = demo2(request2, "Paul").text
    assert response1 == response2 == "demo2: Henri"


def test_each_function_is_cached_separately_for_the_life_of_the_process():
    request1 = mock.MagicMock()
    request1.response = Response()
    response1 = demo1(request1).text

    request2 = mock.MagicMock()
    request2.response = Response()
    response2 = demo2(request2).text

    assert response1 != response2
    assert response1 == "demo1"
    assert response2 == "demo2: Henri"


def test_should_not_cache_responses():
    request = mock.MagicMock()
    request.response = HTTPOk()

    with pytest.raises(ValueError):
        demo3(request)


def test_cache_forever_copies_headers_instead_of_aliasing_first_response():
    @cache_forever
    def view_with_csp(request):
        request.response.headers["Content-Security-Policy"] = "default-src 'self'"
        return "ok"

    request1 = mock.MagicMock()
    request1.response = Response()
    resp1 = view_with_csp(request1)
    resp1.headers["X-Per-Request"] = "first-only"

    request2 = mock.MagicMock()
    request2.response = Response()
    resp2 = view_with_csp(request2)
    assert resp2.headers["Content-Security-Policy"] == "default-src 'self'"
    assert "X-Per-Request" not in resp2.headers


def test_deprecate_kwargs_maps_old_to_new():
    @deprecate_kwargs({"old": "new"})
    def func(new=None):
        return new

    with pytest.warns(DeprecationWarning, match="'old' is deprecated, use 'new'"):
        assert func(old="value") == "value"


def test_deprecate_kwargs_preserves_explicit_new_param():
    @deprecate_kwargs({"old": "new"})
    def func(new=None):
        return new

    with pytest.warns(DeprecationWarning, match="'old' is deprecated, use 'new'"):
        assert func(old="deprecated_val", new="explicit_val") == "explicit_val"
