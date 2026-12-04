import time
import unittest
import urllib.parse
from unittest import mock

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

from kinto.core.testing import DummyRequest
from kinto.plugins.openid import OpenIDConnectPolicy
from kinto.plugins.openid.utils import (
    fetch_openid_config,
    is_trusted_callback,
    login_token_cache_key,
)

from .. import support


def get_openid_configuration(url):
    base_url = url.replace("/.well-known/openid-configuration", "")
    m = mock.Mock()
    m.json.return_value = {
        "issuer": "{base_url} issuer".format(base_url=base_url),
        "authorization_endpoint": "{base_url}/authorize".format(base_url=base_url),
        "userinfo_endpoint": "{base_url}/oauth/user".format(base_url=base_url),
        "token_endpoint": "{base_url}/oauth/token".format(base_url=base_url),
        "jwks_uri": "{base_url}/jwks".format(base_url=base_url),
    }
    return m


class OpenIDWebTest(support.BaseWebTest, unittest.TestCase):
    @classmethod
    def make_app(cls, *args, **kwargs):
        with mock.patch("kinto.plugins.openid.requests.get") as get:
            get.side_effect = get_openid_configuration
            return super(OpenIDWebTest, cls).make_app(*args, **kwargs)

    @classmethod
    def get_app_settings(cls, extras=None):
        settings = super().get_app_settings(extras)
        openid_policy = "kinto.plugins.openid.OpenIDConnectPolicy"
        settings["includes"] = "kinto.plugins.openid"
        settings["multiauth.policies"] = "auth0 google"
        settings["multiauth.policy.auth0.use"] = openid_policy
        settings["multiauth.policy.auth0.issuer"] = "https://auth0-issuer"
        settings["multiauth.policy.auth0.client_id"] = "abc"
        settings["multiauth.policy.auth0.client_secret"] = "xyz"
        settings["multiauth.policy.auth0.audience"] = "nonprod"
        settings["multiauth.policy.auth0.trusted_callback_urls"] = (
            "http://ui.kinto.example.com/* https://*.example.org:*/admin/*"
        )

        settings["multiauth.policy.google.use"] = openid_policy
        settings["multiauth.policy.google.issuer"] = "https://google-issuer"
        settings["multiauth.policy.google.client_id"] = "123"
        settings["multiauth.policy.google.client_secret"] = "789"
        settings["multiauth.policy.google.userid_field"] = "email"
        settings["multiauth.policy.google.header_type"] = "Bearer+OIDC"
        settings["multiauth.policy.google.trusted_callback_urls"] = "http://ui.kinto.example.com/*"
        return settings

    def test_openid_multiple_providers(self):
        resp = self.app.get("/")
        capabilities = resp.json["capabilities"]
        providers = capabilities["openid"]["providers"]
        assert len(providers) == 2


class OpenIDWithoutPolicyTest(support.BaseWebTest, unittest.TestCase):
    @classmethod
    def get_app_settings(cls, extras=None):
        settings = super().get_app_settings(extras)
        settings["includes"] = "kinto.plugins.openid"
        return settings

    def test_openid_capability_is_not_added(self):
        resp = self.app.get("/")
        capabilities = resp.json["capabilities"]
        assert "openid" not in capabilities


class OpenIDOnePolicyTest(support.BaseWebTest, unittest.TestCase):
    @classmethod
    def make_app(cls, *args, **kwargs):
        with mock.patch("kinto.plugins.openid.requests.get") as get:
            get.side_effect = get_openid_configuration
            return super(OpenIDOnePolicyTest, cls).make_app(*args, **kwargs)

    @classmethod
    def get_app_settings(cls, extras=None):
        settings = super().get_app_settings(extras)
        openid_policy = "kinto.plugins.openid.OpenIDConnectPolicy"
        settings["includes"] = "kinto.plugins.openid"
        settings["multiauth.policies"] = "google"
        settings["multiauth.policy.auth0.use"] = openid_policy
        settings["multiauth.policy.auth0.issuer"] = "https://auth0-issuer"
        settings["multiauth.policy.auth0.client_id"] = "abc"
        settings["multiauth.policy.auth0.client_secret"] = "xyz"
        settings["multiauth.policy.auth0.audience"] = "prod"

        settings["multiauth.policy.google.use"] = openid_policy
        settings["multiauth.policy.google.issuer"] = "https://google-issuer"
        settings["multiauth.policy.google.client_id"] = "123"
        settings["multiauth.policy.google.client_secret"] = "789"
        settings["multiauth.policy.google.userid_field"] = "email"
        return settings

    def test_openid_one_provider(self):
        resp = self.app.get("/")
        capabilities = resp.json["capabilities"]
        providers = capabilities["openid"]["providers"]
        assert len(providers) == 1

    def test_profile_is_exposed(self):
        key = "openid:verify:24c5005651efc3cda836c2985ba1a7c8349af2e18d8f33157eaa2719ab9d20f3"
        profile = {"sub": "abcd", "email": "foobar@tld.com"}
        self.app.app.registry.cache.set(key, profile, ttl=30)
        with mock.patch("kinto.plugins.openid.utils.requests.get") as m:
            m.return_value.json.return_value = {
                "userinfo_endpoint": "http://uinfo",
                "jwks_uri": "https://jwks",
            }
            fetch_openid_config("https://fxa")

        resp = self.app.get("/", headers={"Authorization": "Bearer avrbnnbrbr"})
        assert "profile" in resp.json["user"]
        assert resp.json["user"]["profile"] == {"sub": "abcd", "email": "foobar@tld.com"}


class HelloViewTest(OpenIDWebTest):
    def test_openid_capability_if_enabled(self):
        resp = self.app.get("/")
        capabilities = resp.json["capabilities"]
        assert "openid" in capabilities
        assert len(capabilities["openid"]["providers"]) == 2
        assert "userinfo_endpoint" in capabilities["openid"]["providers"][0]
        assert "auth_path" in capabilities["openid"]["providers"][0]

    def test_header_type_is_exposed_per_provider(self):
        resp = self.app.get("/")
        providers = resp.json["capabilities"]["openid"]["providers"]
        assert [p["header_type"] for p in providers] == ["Bearer", "Bearer+OIDC"]

    def test_openid_in_openapi(self):
        resp = self.app.get("/__api__")
        assert "auth0" in resp.json["securityDefinitions"]
        auth = resp.json["securityDefinitions"]["auth0"]["authorizationUrl"]
        assert auth == "https://auth0-issuer/authorize"


class PolicyTest(unittest.TestCase):
    def setUp(self):
        mocked = mock.patch("kinto.plugins.openid.requests.get")
        self.mocked_get = mocked.start()
        self.addCleanup(mocked.stop)

        self.policy = OpenIDConnectPolicy(issuer="https://idp", client_id="abc")

        self.request = DummyRequest()
        self.request.registry.cache.get.return_value = None

        mocked = mock.patch.object(self.policy, "_verify_token")
        self.verify = mocked.start()
        self.addCleanup(mocked.stop)
        self.verify.return_value = {"sub": "userid"}

    def test_returns_none_if_no_authorization(self):
        assert self.policy.unauthenticated_userid(self.request) is None

    def test_returns_header_type_in_forget(self):
        h = self.policy.forget(self.request)
        assert "Bearer " in h[0][1]

    def test_header_type_can_be_configured(self):
        self.policy.header_type = "bearer+oidc"
        h = self.policy.forget(self.request)
        assert "bearer+oidc " in h[0][1]

    def test_returns_none_if_no_authorization_prefix(self):
        self.request.headers["Authorization"] = "avrbnnbrbr"
        assert self.policy.unauthenticated_userid(self.request) is None

    def test_returns_none_if_bad_prefix(self):
        self.request.headers["Authorization"] = "Basic avrbnnbrbr"
        assert self.policy.unauthenticated_userid(self.request) is None

    def test_can_specify_only_opaque_access_token(self):
        self.request.headers["Authorization"] = "Bearer xyz"
        assert self.policy.unauthenticated_userid(self.request) == "userid"
        self.verify.assert_called_with("xyz", self.request)

    def test_returns_none_if_no_cache_and_invalid_access_token(self):
        self.request.headers["Authorization"] = "Bearer xyz"
        self.request.registry.cache.get.return_value = None
        self.verify.return_value = None
        assert self.policy.unauthenticated_userid(self.request) is None
        assert not self.request.registry.cache.set.called

    def test_payload_is_read_from_cache(self):
        self.request.headers["Authorization"] = "Bearer xyz"
        self.request.registry.cache.get.return_value = {"sub": "me"}
        assert self.policy.unauthenticated_userid(self.request) == "me"
        assert not self.verify.called
        assert not self.request.registry.cache.set.called

    def test_payload_is_stored_in_cache(self):
        self.request.headers["Authorization"] = "Bearer xyz"
        assert self.policy.unauthenticated_userid(self.request) == "userid"
        assert self.request.registry.cache.set.called

    def test_payload_is_read_from_cache_but_differently_by_access_token(self):
        # State to keep track of cache keys queried.
        cache_keys_used = []

        def mocked_cache_get(cache_key):
            # This makes sure the same cache key is not used twice
            assert cache_key not in cache_keys_used
            cache_keys_used.append(cache_key)
            if len(cache_keys_used) == 1:
                return {"sub": "me"}
            elif len(cache_keys_used) == 2:
                return {"sub": "you"}

        self.request.registry.cache.get.side_effect = mocked_cache_get

        self.request.headers["Authorization"] = "Bearer xyz"
        assert self.policy.unauthenticated_userid(self.request) == "me"

        # Change the Authorization header the second time
        self.request.headers["Authorization"] = "Bearer abc"
        assert self.policy.unauthenticated_userid(self.request) == "you"


class VerifyTokenTest(unittest.TestCase):
    @classmethod
    def setUpClass(self):
        # Populate OpenID config cache.
        with mock.patch("kinto.plugins.openid.utils.requests.get") as m:
            m.return_value.json.return_value = {
                "userinfo_endpoint": "http://uinfo",
                "jwks_uri": "https://jwks",
            }
            fetch_openid_config("https://fxa")

    def setUp(self):
        mocked = mock.patch("kinto.plugins.openid.requests.get")
        self.mocked_get = mocked.start()
        self.addCleanup(mocked.stop)

        self.policy = OpenIDConnectPolicy(issuer="https://fxa", client_id="abc")

        self.request = DummyRequest()
        self.request.registry.settings["userid_hmac_secret"] = "secret"
        # Access token obtained with login flow.
        self.request.registry.cache.get.return_value = True

    def test_returns_none_if_access_token_was_not_obtained_with_login(self):
        self.request.registry.cache.get.return_value = None
        assert self.policy._verify_token("abc", self.request) is None
        assert not self.mocked_get.called
        self.request.registry.cache.get.assert_called_with(
            login_token_cache_key("secret", "https://fxa", "abc", "abc")
        )

    def test_fetches_userinfo_if_id_token_is_none(self):
        self.mocked_get.return_value.json.side_effect = [{"sub": "me"}]
        payload = self.policy._verify_token("abc", self.request)
        assert payload["sub"] == "me"

    def test_returns_none_if_fetching_userinfo_fails(self):
        self.mocked_get.return_value.raise_for_status.side_effect = ValueError
        payload = self.policy._verify_token("abc", self.request)
        assert payload is None

    def test_returns_none_if_configured_audience_does_not_match(self):
        self.policy.audience = "rs-nonprod"
        with mock.patch.object(self.policy, "_decode_jwt") as mocked:
            mocked.return_value = None
            payload = self.policy._verify_token("abc", self.request)

        assert payload is None
        assert not self.mocked_get.called

    def test_fetches_userinfo_if_configured_audience_matches(self):
        self.policy.audience = "rs-nonprod"
        self.mocked_get.return_value.json.side_effect = [{"sub": "me"}]
        with mock.patch.object(self.policy, "_decode_jwt") as mocked:
            mocked.return_value = mock.sentinel  # not None
            payload = self.policy._verify_token("abc", self.request)

        assert payload["sub"] == "me"

    def test_audience_is_verified_with_provider_jwks(self):
        self.policy.audience = "rs-nonprod"
        self.policy.oid_config = {
            **self.policy.oid_config,
            "issuer": "https://fxa",
        }
        signing_key = mock.Mock()
        signing_key.key = "public-key"
        signing_key.algorithm_name = "RS256"

        with (
            mock.patch("kinto.plugins.openid.jwt.PyJWKClient") as jwks_client,
            mock.patch("kinto.plugins.openid.jwt.decode") as decode,
        ):
            jwks_client.return_value.get_signing_key_from_jwt.return_value = signing_key
            assert self.policy._decode_jwt("abc") is not None

            # Call again.
            self.policy._decode_jwt("abc")

        jwks_client.assert_called_once_with("https://jwks")
        jwks_client.return_value.get_signing_key_from_jwt.assert_called_with("abc")
        decode.assert_called_with(
            "abc",
            "public-key",
            algorithms=["RS256"],
            audience="rs-nonprod",
            issuer="https://fxa",
        )

    def test_signed_jwt_with_matching_audience_is_decoded(self):
        self.policy.audience = "rs-nonprod"
        private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        jwk = RSAAlgorithm.to_jwk(private_key.public_key(), as_dict=True)
        signing_key = jwt.PyJWK({**jwk, "kid": "key-1"})
        claims = {"iss": "https://fxa", "aud": "rs-nonprod", "exp": int(time.time()) + 60}
        token = jwt.encode(claims, private_key, algorithm="RS256", headers={"kid": "key-1"})

        with mock.patch("kinto.plugins.openid.jwt.PyJWKClient") as jwks_client:
            jwks_client.return_value.get_signing_key_from_jwt.return_value = signing_key
            assert self.policy._decode_jwt(token) == claims

            other = jwt.encode(
                {**claims, "aud": "other"},
                private_key,
                algorithm="RS256",
                headers={"kid": "key-1"},
            )
            assert self.policy._decode_jwt(other) is None

    def test_return_none_if_token_is_invalid(self):
        self.policy.audience = "rs-nonprod"
        signing_key = mock.Mock()
        signing_key.key = "public-key"
        with (
            mock.patch("kinto.plugins.openid.jwt.PyJWKClient") as jwks_client,
            mock.patch("kinto.plugins.openid.jwt.decode") as decode,
        ):
            jwks_client.return_value.get_signing_key_from_jwt.return_value = signing_key
            decode.side_effect = jwt.exceptions.InvalidAudienceError
            assert self.policy._verify_token("abc", self.request) is None


class LoginViewTest(OpenIDWebTest):
    def test_returns_400_if_parameters_are_missing_or_bad(self):
        self.app.get("/openid/auth0/login", status=400)
        self.app.get("/openid/auth0/login", params={"callback": "http://no-scope"}, status=400)
        self.app.get(
            "/openid/auth0/login", params={"callback": "bad", "scope": "openid"}, status=400
        )

    def test_returns_400_if_provider_is_unknown(self):
        self.app.get("/openid/fxa/login", status=400)

    def test_returns_400_if_scope_is_not_allowed(self):
        cb = "http://ui.kinto.example.com"
        for scope in ("openid email offline_access", "openid https://mail.google.com/"):
            resp = self.app.get(
                "/openid/auth0/login", params={"callback": cb, "scope": scope}, status=400
            )
            assert resp.json["details"][0]["name"] == "scope"
            assert "Scopes not allowed" in resp.json["message"]

    def test_default_scopes_are_allowed(self):
        cb = "http://ui.kinto.example.com"
        params = {"callback": cb, "scope": "openid email profile"}
        self.app.get("/openid/auth0/login", params=params, status=307)

    def test_returns_400_if_email_is_not_in_scope_when_userid_field_is_email(self):
        scope = "openid"
        cb = "http://ui.kinto.example.com"
        self.app.get("/openid/auth0/login", params={"callback": cb, "scope": scope}, status=307)
        # See config above (email is userid field)
        self.app.get("/openid/google/login", params={"callback": cb, "scope": scope}, status=400)

    def test_returns_400_if_prompt_is_not_recognized(self):
        scope = "openid"
        cb = "http://ui"
        self.app.get(
            "/openid/auth0/login",
            params={"callback": cb, "scope": scope, "prompt": "junk"},
            status=400,
        )

    def test_redirects_to_the_identity_provider(self):
        params = {"callback": "http://ui.kinto.example.com", "scope": "openid"}
        resp = self.app.get("/openid/auth0/login", params=params, status=307)
        location = resp.headers["Location"]
        assert "auth0-issuer/authorize?" in location
        assert "%2Fv1%2Fopenid%2Fauth0%2Ftoken" in location
        assert "scope=openid" in location
        assert "client_id=abc" in location
        assert "audience=nonprod" in location

    def test_redirects_to_the_identity_provider_without_audience(self):
        params = {"callback": "http://ui.kinto.example.com", "scope": "openid email"}
        resp = self.app.get("/openid/google/login", params=params, status=307)
        location = resp.headers["Location"]
        assert "google-issuer/authorize?" in location
        assert "audience" not in location

    def test_redirects_to_the_identity_provider_with_prompt_none(self):
        params = {"callback": "http://ui.kinto.example.com", "scope": "openid", "prompt": "none"}
        resp = self.app.get("/openid/auth0/login", params=params, status=307)
        location = resp.headers["Location"]
        assert "auth0-issuer/authorize?" in location
        assert "%2Fv1%2Fopenid%2Fauth0%2Ftoken" in location
        assert "scope=openid" in location
        assert "client_id=abc" in location
        assert "prompt=none" in location

    def test_callback_is_stored_in_cache(self):
        params = {"callback": "http://ui.kinto.example.com", "scope": "openid"}
        with mock.patch("kinto.plugins.openid.views.random_bytes_hex") as m:
            m.return_value = "key"
            self.app.get("/openid/auth0/login", params=params, status=307)

        cached = self.app.app.registry.cache.get("openid:state:key")
        assert cached == "http://ui.kinto.example.com"


class LoginAllowedScopesTest(OpenIDWebTest):
    @classmethod
    def get_app_settings(cls, extras=None):
        settings = super().get_app_settings(extras)
        settings["multiauth.policy.auth0.allowed_scopes"] = "openid offline_access"
        return settings

    def login(self, scope, provider="auth0", status=307):
        params = {"callback": "http://ui.kinto.example.com", "scope": scope}
        return self.app.get(f"/openid/{provider}/login", params=params, status=status)

    def test_configured_scopes_are_allowed(self):
        self.login("openid offline_access")

    def test_other_scopes_are_rejected(self):
        resp = self.login("openid email", status=400)
        assert "Scopes not allowed: email" in resp.json["message"]

    def test_allowed_scopes_are_per_provider(self):
        self.login("openid email offline_access", provider="google", status=400)


class LoginCallbackTest(OpenIDWebTest):
    def login(self, callback, provider="auth0", status=307):
        params = {"callback": callback, "scope": "openid email"}
        return self.app.get(f"/openid/{provider}/login", params=params, status=status)

    def test_trusted_callbacks_are_accepted(self):
        self.login("http://ui.kinto.example.com")
        self.login("http://ui.kinto.example.com/#/auth/abc/")
        self.login("HTTP://UI.kinto.example.com:80/?token=")
        self.login("https://admin.example.org/admin/#tokens=")
        self.login("https://a.b.example.org:8443/admin/")

    def test_untrusted_callbacks_are_rejected(self):
        for callback in (
            "http://evil.com/",
            "https://ui.kinto.example.com/",
            "http://ui.kinto.example.com:8080/",
            "http://ui.kinto.example.com.evil.com/",
            "http://ui.kinto.example.com@evil.com/",
            "http://ui.kinto.example.com:80@evil.com/",
            "http://evil.com#@ui.kinto.example.com/",
            "https://example.org/admin/",
            "https://admin.example.org/other/",
            "http://localhost/v1/admin/",
        ):
            resp = self.login(callback, status=400)
            assert resp.json["details"][0]["name"] == "callback", callback

    def test_trusted_callbacks_are_per_provider(self):
        self.login("https://admin.example.org/admin/", provider="google", status=400)


class IsTrustedCallbackTest(unittest.TestCase):
    def test_wildcards_match_host_port_and_path(self):
        trusted = ["https://*.example.com:*/admin/*"]
        assert is_trusted_callback("https://a.example.com:8443/admin/#tokens=", trusted)
        assert not is_trusted_callback("https://a.example.com:8443/other/", trusted)
        assert not is_trusted_callback("https://a.example.com.evil.com/admin/", trusted)

    def test_default_ports_are_normalized(self):
        assert is_trusted_callback("https://example.com:443/", ["https://example.com"])
        assert is_trusted_callback("https://example.com", ["https://example.com:443/"])
        assert not is_trusted_callback("https://example.com", ["https://example.com/admin/"])

    def test_ipv6_hosts_are_supported(self):
        assert is_trusted_callback("http://[::1]:8000/", ["http://[::1]:*/*"])
        assert not is_trusted_callback("http://[::2]:8000/", ["http://[::1]:*/*"])

    def test_only_star_is_a_wildcard(self):
        assert is_trusted_callback("https://example.com/?a=", ["https://example.com/?a=*"])
        assert not is_trusted_callback("https://example.com/xa=", ["https://example.com/?a=*"])

    def test_ambiguous_urls_are_rejected(self):
        trusted = ["https://trusted.com/*", "https://*.trusted.com/*"]
        for callback in (
            "https://trusted.com@evil.com/",
            "https://evil.com\\.trusted.com/",
            "https://evil.com%2F.trusted.com/",
            "https://evil.com\t.trusted.com/",
            "https://evil.com_.trusted.com/",
            "https://@trusted.com/",
            "https://trusted.com:443:443/",
            "https://trusted.com:44x/",
            "https://[::1x]/",
            "javascript://trusted.com/%0aalert(1)",
            "//trusted.com/",
            "https://trusted.com/admin/../other/",
            "https://trusted.com/admin/%2e%2e/other/",
            "https://trusted.com/admin/%2E./other/",
            "https://trusted.com/admin/./../other/#t=",
            "https://trusted.com/admin/..\\other/",
            "https://trusted.com/admin/..",
        ):
            assert not is_trusted_callback(callback, trusted), callback

    def test_dots_outside_path_segments_are_allowed(self):
        trusted = ["https://trusted.com/*"]
        assert is_trusted_callback("https://trusted.com/admin/v1..2/file.html", trusted)
        assert is_trusted_callback("https://trusted.com/admin/?next=../other/", trusted)
        assert is_trusted_callback("https://trusted.com/admin/#t=../other/", trusted)

    def test_malformed_trusted_urls_are_ignored(self):
        assert not is_trusted_callback(
            "https://trusted.com/", ["trusted.com", "*", "http://[::1/"]
        )

    def test_malformed_callbacks_are_rejected(self):
        trusted = ["https://*/*"]
        assert not is_trusted_callback("https://[::1/", trusted)
        assert not is_trusted_callback("https://trusted.com/\x00", trusted)


class LoginDefaultCallbackTest(OpenIDWebTest):
    @classmethod
    def get_app_settings(cls, extras=None):
        settings = super().get_app_settings(extras)
        del settings["multiauth.policy.auth0.trusted_callback_urls"]
        return settings

    def login(self, callback, status=307):
        params = {"callback": callback, "scope": "openid"}
        environ = {"HTTP_HOST": "kinto.example.com"}
        return self.app.get(
            "/openid/auth0/login", params=params, extra_environ=environ, status=status
        )

    def test_local_clients_are_trusted_by_default(self):
        self.login("http://localhost:8000/#token=")
        self.login("http://127.0.0.1:53682/")

    def test_admin_is_not_trusted_if_plugin_is_disabled(self):
        self.login("http://kinto.example.com/v1/admin/#/auth/abc/", status=400)

    def test_other_origins_are_rejected_by_default(self):
        self.login("http://ui.kinto.example.com/", status=400)
        self.login("https://kinto.example.com/v1/admin/", status=400)
        self.login("http://localhost:8000@evil.com/", status=400)
        self.login("http://localhost.evil.com:8000/", status=400)


class LoginDefaultCallbackWithAdminTest(LoginDefaultCallbackTest):
    @classmethod
    def get_app_settings(cls, extras=None):
        settings = super().get_app_settings(extras)
        settings["includes"] = "kinto.plugins.openid kinto.plugins.admin"
        return settings

    def test_admin_is_not_trusted_if_plugin_is_disabled(self):
        pass  # Plugin is enabled here.

    def test_admin_is_trusted_by_default(self):
        self.login("http://kinto.example.com/v1/admin/#/auth/abc/")

    def test_other_server_paths_are_rejected_by_default(self):
        self.login("http://kinto.example.com/v1/", status=400)
        self.login("http://kinto.example.com/v1/buckets?token=", status=400)
        self.login("http://kinto.example.com/v1/administrator/", status=400)


class TokenViewTest(OpenIDWebTest):
    def test_returns_400_if_parameters_are_missing_or_bad(self):
        self.app.get("/openid/auth0/token", status=400)
        self.app.get("/openid/auth0/token", params={"code": "abc"}, status=400)
        self.app.get("/openid/auth0/token", params={"state": "abc"}, status=400)

    def test_returns_400_if_provider_is_unknown(self):
        self.app.get("/openid/fxa/token", status=400)

    def test_returns_400_if_state_is_invalid(self):
        self.app.get("/openid/auth0/token", params={"code": "abc", "state": "abc"}, status=400)

    def test_code_is_traded_using_client_secret(self):
        self.app.app.registry.cache.set("openid:state:key", "http://ui", ttl=100)
        with mock.patch("kinto.plugins.openid.views.requests.post") as m:
            m.return_value.text = '{"access_token": "token"}'
            self.app.get("/openid/auth0/token", params={"code": "abc", "state": "key"})
            m.assert_called_with(
                "https://auth0-issuer/oauth/token",
                data={
                    "code": "abc",
                    "client_id": "abc",
                    "client_secret": "xyz",
                    "redirect_uri": "http://localhost/v1/openid/auth0/token",
                    "grant_type": "authorization_code",
                },
            )

    def test_state_cannot_be_reused(self):
        self.app.app.registry.cache.set("openid:state:key", "http://ui", ttl=100)
        with mock.patch("kinto.plugins.openid.views.requests.post") as m:
            m.return_value.text = '{"access_token": "token"}'
            self.app.get("/openid/auth0/token", params={"code": "abc", "state": "key"})
            self.app.get("/openid/auth0/token", params={"code": "abc", "state": "key"}, status=400)

    def test_redirects_to_callback_using_authorization_response(self):
        self.app.app.registry.cache.set("openid:state:key", "http://ui/#token=", ttl=100)
        with mock.patch("kinto.plugins.openid.views.requests.post") as m:
            m.return_value.text = '{"access_token": "token"}'
            resp = self.app.get(
                "/openid/auth0/token", params={"code": "abc", "state": "key"}, status=307
            )
        location = resp.headers["Location"]
        assert location == "http://ui/#token=eyJhY2Nlc3NfdG9rZW4iOiAidG9rZW4ifQ%3D%3D"


class TokenViewTradeTest(OpenIDWebTest):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        jwk = RSAAlgorithm.to_jwk(cls.private_key.public_key(), as_dict=True)
        cls.signing_key = jwt.PyJWK({**jwk, "kid": "key-1"})

    def setUp(self):
        super().setUp()
        self.app.app.registry.cache.set("openid:state:key", "http://ui/#tokens=", ttl=100)
        # Mock call to trade on provider.
        patch = mock.patch("kinto.plugins.openid.views.requests.post")
        self.mocked_post = patch.start()
        self.addCleanup(patch.stop)
        self.tokens: dict = {
            "access_token": "opaque",
            "id_token": self.id_token(),
            "expires_in": 600,
        }
        self.mocked_post.return_value.ok = True
        self.mocked_post.return_value.json.side_effect = lambda: self.tokens
        self.mocked_post.return_value.text = "{}"
        # Mock provider keys.
        patch = mock.patch("kinto.plugins.openid.views.jwt.PyJWKClient")
        jwks_client = patch.start()
        self.addCleanup(patch.stop)
        jwks_client.return_value.get_signing_key_from_jwt.return_value = self.signing_key

    def id_token(self, key=None, algorithm="RS256", **claims):
        claims = {
            "iss": "https://google-issuer issuer",
            "aud": "123",
            "sub": "me",
            "exp": int(time.time()) + 60,
            **claims,
        }
        return jwt.encode(claims, key or self.private_key, algorithm, headers={"kid": "key-1"})

    def trade(self):
        return self.app.get(
            "/openid/google/token", params={"code": "abc", "state": "key"}, status=307
        )

    def login_token_ttl(self):
        hmac_secret = self.app.app.registry.settings["userid_hmac_secret"]
        key = login_token_cache_key(hmac_secret, "https://google-issuer", "123", "opaque")
        return self.app.app.registry.cache.ttl(key)


class TokenViewLoginTokenTest(TokenViewTradeTest):
    def test_access_token_is_remembered_until_it_expires(self):
        self.trade()
        assert 590 < self.login_token_ttl() <= 600

    def test_verification_ttl_is_used_if_expires_in_is_missing_or_invalid(self):
        for expires_in in (None, "soon"):
            self.app.app.registry.cache.set("openid:state:key", "http://ui/#tokens=", ttl=100)
            self.tokens["expires_in"] = expires_in
            if expires_in is None:
                del self.tokens["expires_in"]
            self.trade()
            assert 86390 < self.login_token_ttl() <= 86400

    def test_access_token_is_remembered_at_most_30_days(self):
        self.tokens["expires_in"] = 365 * 24 * 3600
        self.trade()
        assert 30 * 24 * 3600 - 10 < self.login_token_ttl() <= 30 * 24 * 3600

    def test_access_token_is_not_remembered_if_expired(self):
        self.tokens["expires_in"] = 0
        self.trade()
        assert self.login_token_ttl() < 0

    def test_access_token_is_not_remembered_if_trade_failed(self):
        self.mocked_post.return_value.ok = False
        self.trade()
        assert self.login_token_ttl() < 0

    def test_access_token_is_not_remembered_if_response_is_not_json(self):
        self.mocked_post.return_value.json.side_effect = ValueError
        self.trade()
        assert self.login_token_ttl() < 0

    def test_access_token_obtained_with_login_can_be_used(self):
        providers = self.app.get("/").json["capabilities"]["openid"]["providers"]
        header_type = [p["header_type"] for p in providers if p["name"] == "google"][0]
        self.trade()
        with mock.patch("kinto.plugins.openid.requests.get") as mocked_get:
            mocked_get.return_value.json.return_value = {"sub": "me", "email": "me@tld.com"}
            resp = self.app.get("/", headers={"Authorization": f"{header_type} opaque"})
            assert resp.json["user"]["id"].startswith("google:")
            resp = self.app.get("/", headers={"Authorization": f"{header_type} other"})
            assert "user" not in resp.json


class TokenViewIDTokenTest(TokenViewTradeTest):
    def test_valid_id_token_is_accepted(self):
        self.tokens["id_token"] = self.id_token()
        self.trade()
        assert self.login_token_ttl() > 0

    def test_missing_id_token_is_rejected(self):
        for id_token in (None, ""):
            self.app.app.registry.cache.set("openid:state:key", "http://ui/#tokens=", ttl=100)
            self.tokens["id_token"] = id_token
            if id_token is None:
                del self.tokens["id_token"]
            resp = self.trade()
            location = urllib.parse.unquote_plus(resp.headers["Location"])
            assert "error=invalid_token" in location
            assert "error_description=Missing ID token (is 'openid' in scope?)" in location
            assert self.login_token_ttl() < 0

    def test_invalid_id_tokens_are_rejected(self):
        other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        invalid_id_tokens = [
            self.id_token(aud="other"),
            self.id_token(aud=["123", "other"], azp="other"),
            self.id_token(iss="https://other"),
            self.id_token(exp=int(time.time()) - 60),
            self.id_token(key=other_key),
            self.id_token(key="t" * 32, algorithm="HS256"),
            "not-a-jwt",
        ]
        for id_token in invalid_id_tokens:
            self.app.app.registry.cache.set("openid:state:key", "http://ui/#tokens=", ttl=100)
            self.tokens["id_token"] = id_token
            resp = self.app.get(
                "/openid/google/token", params={"code": "abc", "state": "key"}, status=307
            )
            location = urllib.parse.unquote_plus(resp.headers["Location"])
            assert "error=invalid_token&error_description=Invalid ID token" in location
            assert self.login_token_ttl() < 0


class TokenViewErrorTest(OpenIDWebTest):
    """The auth server may redirect back to the token endpoint with an error
    instead of a code (e.g. when audience is not found).  Kinto must forward
    the error to the original callback rather than returning a 400."""

    def test_auth_server_error_redirects_to_callback(self):
        """When the auth server returns error=access_denied (no code),
        the token endpoint must redirect to the stored callback with the error
        forwarded in the querystring."""
        self.app.app.registry.cache.set("openid:state:mystate", "http://ui/?", ttl=100)
        resp = self.app.get(
            "/openid/auth0/token",
            params={"error": "access_denied", "state": "mystate"},
            status=307,
        )
        location = resp.headers["Location"]
        assert "error=access_denied" in location
        assert location.startswith("http://ui/?")

    def test_auth_server_error_includes_error_description(self):
        """error_description from the auth server must also be forwarded."""
        self.app.app.registry.cache.set("openid:state:mystate", "http://ui/?", ttl=100)
        resp = self.app.get(
            "/openid/auth0/token",
            params={
                "error": "access_denied",
                "error_description": "Service not found: kinto-nonprod",
                "state": "mystate",
            },
            status=307,
        )
        location = resp.headers["Location"]
        assert "error=access_denied" in location
        assert "error_description=" in location
        assert "Service+not+found" in location or "Service%20not%20found" in location

    def test_auth_server_error_with_invalid_state_returns_400(self):
        """If the state is unknown even when an error is returned, kinto
        cannot recover the callback and must return 400."""
        self.app.get(
            "/openid/auth0/token",
            params={"error": "access_denied", "state": "unknown-state"},
            status=400,
        )

    def test_auth_server_error_state_cannot_be_reused(self):
        """The state must be consumed even when an error is forwarded."""
        self.app.app.registry.cache.set("openid:state:mystate", "http://ui/?", ttl=100)
        self.app.get(
            "/openid/auth0/token",
            params={"error": "access_denied", "state": "mystate"},
            status=307,
        )
        # Second request with same state must fail.
        self.app.get(
            "/openid/auth0/token",
            params={"error": "access_denied", "state": "mystate"},
            status=400,
        )

    def test_missing_code_and_no_error_returns_400(self):
        """A request with state but neither code nor error is still a bad request."""
        self.app.app.registry.cache.set("openid:state:mystate", "http://ui/?", ttl=100)
        self.app.get(
            "/openid/auth0/token",
            params={"state": "mystate"},
            status=400,
        )
