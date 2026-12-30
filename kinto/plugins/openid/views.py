import base64
import urllib.parse
from typing import Any

import colander
import jwt
import requests
from pyramid import httpexceptions
from pyramid.settings import aslist

from kinto.core import Service, logger
from kinto.core.cornice.validators import colander_validator
from kinto.core.errors import ERRORS, raise_invalid
from kinto.core.resource.schema import ErrorResponseSchema
from kinto.core.schema import URL
from kinto.core.types import Request
from kinto.core.utils import random_bytes_hex

from .utils import (
    DEFAULT_TRUSTED_LOCAL_CALLBACK_URLS,
    fetch_openid_config,
    is_trusted_callback,
    login_token_cache_key,
)


DEFAULT_STATE_TTL_SECONDS = 3600
DEFAULT_STATE_LENGTH = 32
DEFAULT_ALLOWED_SCOPES = "openid email profile"
DEFAULT_VERIFICATION_TTL_SECONDS = 86400
MAX_LOGIN_TOKEN_TTL_SECONDS = 30 * 24 * 3600


class RedirectHeadersSchema(colander.MappingSchema):
    """Redirect response headers."""

    location = colander.SchemaNode(colander.String(), name="Location")


class RedirectResponseSchema(colander.MappingSchema):
    """Redirect response schema."""

    headers = RedirectHeadersSchema()


response_schemas = {
    "307": RedirectResponseSchema(description="Successful redirection."),
    "400": ErrorResponseSchema(description="The request is invalid."),
}


def provider_validator(request: Request, **kwargs: Any) -> None:
    """
    This validator verifies that the validator in URL (eg. /openid/auth0/login)
    is a configured OpenIDConnect policy.
    """
    provider = request.matchdict["provider"]
    used = request.registry.settings.get("multiauth.policy.%s.use" % provider, "")
    if not used.endswith("OpenIDConnectPolicy"):
        request.errors.add("path", "provider", "Unknown provider %r" % provider)


class LoginQuerystringSchema(colander.MappingSchema):
    """
    Querystring schema for the login endpoint.
    """

    callback = URL()
    scope = colander.SchemaNode(colander.String())
    prompt = colander.SchemaNode(
        colander.String(), validator=colander.Regex("none"), missing=colander.drop
    )


class LoginSchema(colander.MappingSchema):
    querystring = LoginQuerystringSchema()


login = Service(
    name="openid_login", path="/openid/{provider}/login", description="Initiate the OAuth2 login"
)


@login.get(
    schema=LoginSchema(),
    validators=(colander_validator, provider_validator),
    response_schemas=response_schemas,
)
def get_login(request: Request) -> None:
    """Initiates to login dance for the specified scopes and callback URI
    using appropriate redirections."""

    # Settings.
    provider = request.matchdict["provider"]
    settings_prefix = "multiauth.policy.%s." % provider
    settings = request.registry.settings
    issuer = settings[settings_prefix + "issuer"]
    client_id = settings[settings_prefix + "client_id"]
    audience = settings.get(settings_prefix + "audience", "")
    userid_field = settings.get(settings_prefix + "userid_field")
    state_ttl = int(settings.get(settings_prefix + "state_ttl_seconds", DEFAULT_STATE_TTL_SECONDS))
    state_length = int(settings.get(settings_prefix + "state_length", DEFAULT_STATE_LENGTH))
    allowed_scopes = set(
        aslist(settings.get(settings_prefix + "allowed_scopes", DEFAULT_ALLOWED_SCOPES))
    )
    trusted_callback_urls: list[str] = aslist(
        settings.get(settings_prefix + "trusted_callback_urls", "")
    )
    if not trusted_callback_urls:
        # By default, only trust local clients and the Kinto Admin plugin if enabled.
        trusted_callback_urls = list(DEFAULT_TRUSTED_LOCAL_CALLBACK_URLS)
        try:
            trusted_callback_urls.append(request.route_url("admin_home") + "*")
        except KeyError:
            pass  # Admin plugin is not enabled.

    # Read OpenID configuration (cached by issuer)
    oid_config = fetch_openid_config(issuer)
    auth_endpoint = oid_config["authorization_endpoint"]

    scope = request.GET["scope"]
    callback = request.GET["callback"]
    prompt = request.GET.get("prompt")

    # Do not let clients obtain tokens with more permissions than necessary
    # (eg. ``offline_access`` for refresh tokens).
    scopes = scope.split()
    unknown_scopes = sorted(set(scopes) - allowed_scopes)
    if unknown_scopes:
        error_details = {
            "name": "scope",
            "description": "Scopes not allowed: %s" % ", ".join(unknown_scopes),
        }
        raise_invalid(request, **error_details)
    # Tokens will be sent to the callback URL. Make sure it can be trusted.
    if not is_trusted_callback(callback, trusted_callback_urls):
        error_details = {
            "name": "callback",
            "description": "Untrusted callback URL",
        }
        raise_invalid(request, **error_details)

    # Check that email scope is requested if userid field is configured as email.
    if userid_field == "email" and "email" not in scopes:
        error_details = {
            "name": "scope",
            "description": "Provider %s requires 'email' scope" % provider,
        }
        raise_invalid(request, **error_details)

    # Generate a random string as state.
    # And save it until code is traded.
    state = random_bytes_hex(state_length)
    request.registry.cache.set("openid:state:" + state, callback, ttl=state_ttl)

    # Redirect the client to the Identity Provider that will eventually redirect
    # to the OpenID token endpoint.
    token_uri = request.route_url("openid_token", provider=provider)
    params = dict(
        client_id=client_id, response_type="code", scope=scope, redirect_uri=token_uri, state=state
    )
    if prompt:
        # The 'prompt' parameter is optional.
        params["prompt"] = prompt
    if audience != "":
        params["audience"] = audience
    redirect = f"{auth_endpoint}?{urllib.parse.urlencode(params)}"
    raise httpexceptions.HTTPTemporaryRedirect(redirect)


def validate_token_querystring(node, value):
    """Enforce that exactly one of (code, error) is present, never both."""
    has_code = "code" in value
    has_error = "error" in value

    if has_code == has_error:
        raise colander.Invalid(
            node,
            "Provide either 'state' and 'code', or 'error' and 'error_description', but not both.",
        )


class TokenQuerystringSchema(colander.MappingSchema):
    """
    Querystring schema for the token endpoint.
    """

    code = colander.SchemaNode(colander.String(), missing=colander.drop)
    state = colander.SchemaNode(colander.String())
    error = colander.SchemaNode(colander.String(), missing=colander.drop)
    error_description = colander.SchemaNode(colander.String(), missing=colander.drop)

    validator = staticmethod(validate_token_querystring)


class TokenSchema(colander.MappingSchema):
    querystring = TokenQuerystringSchema()


token = Service(name="openid_token", path="/openid/{provider}/token", description="")


@token.get(schema=TokenSchema(), validators=(colander_validator, provider_validator))
def get_token(request: Request) -> None:
    """Trades the specified code and state against access and ID tokens.
    The client is redirected to the original ``callback`` URI with the
    result in querystring."""

    # Settings.
    provider = request.matchdict["provider"]
    settings_prefix = "multiauth.policy.%s." % provider
    settings = request.registry.settings
    issuer = settings[settings_prefix + "issuer"]
    client_id = settings[settings_prefix + "client_id"]
    client_secret = settings[settings_prefix + "client_secret"]

    state = request.GET["state"]

    # If the auth server returned an error (e.g. access_denied when audience
    # is not found), forward it back to the callback URI instead of trying
    # to trade a code that was never issued.
    error = request.GET.get("error")
    if error:
        callback = request.registry.cache.delete("openid:state:" + state)
        if callback is None:
            error_details = {
                "name": "state",
                "description": "Invalid state",
                "errno": ERRORS.INVALID_AUTH_TOKEN.value,
            }
            raise_invalid(request, **error_details)
        error_params = {"error": error}
        error_description = request.GET.get("error_description")
        if error_description:
            error_params["error_description"] = error_description
        redirect = callback + urllib.parse.urlencode(error_params)
        raise httpexceptions.HTTPTemporaryRedirect(redirect)

    # Read OpenID configuration (cached by issuer)
    oid_config = fetch_openid_config(issuer)
    token_endpoint = oid_config["token_endpoint"]

    code = request.GET["code"]

    # State can be used only once.
    callback = request.registry.cache.delete("openid:state:" + state)
    if callback is None:
        error_details = {
            "name": "state",
            "description": "Invalid state",
            "errno": ERRORS.INVALID_AUTH_TOKEN.value,
        }
        raise_invalid(request, **error_details)

    # Trade the code for tokens on the Identity Provider.
    # Google Identity requires to specify again redirect_uri.
    redirect_uri = request.route_url("openid_token", provider=provider)
    data = {
        "code": code,
        "client_id": client_id,
        "client_secret": client_secret,
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
    }
    resp = requests.post(token_endpoint, data=data)

    # Remember the access tokens obtained here until they expire.
    try:
        tokens = resp.json()
    except ValueError:
        tokens = None
    if resp.ok and isinstance(tokens, dict) and tokens.get("access_token"):
        id_token = tokens.get("id_token")
        error_description = None
        if not id_token:
            error_description = "Missing ID token (is 'openid' in scope?)"
        elif not is_valid_id_token(id_token, oid_config, client_id):
            error_description = "Invalid ID token"
        if error_description:
            logger.debug("%s from %s", error_description, issuer)
            error_params = {"error": "invalid_token", "error_description": error_description}
            redirect = callback + urllib.parse.urlencode(error_params)
            raise httpexceptions.HTTPTemporaryRedirect(redirect)

        default_ttl = int(
            settings.get(
                settings_prefix + "verification_ttl_seconds", DEFAULT_VERIFICATION_TTL_SECONDS
            )
        )
        expires_in = tokens.get("expires_in", default_ttl)
        if isinstance(expires_in, bool):
            ttl = default_ttl
        else:
            try:
                ttl = int(expires_in)
            except (TypeError, ValueError):
                ttl = default_ttl
        ttl = min(ttl, MAX_LOGIN_TOKEN_TTL_SECONDS)
        if ttl > 0:
            hmac_secret = settings["userid_hmac_secret"]
            access_token = str(tokens["access_token"])
            cache_key = login_token_cache_key(hmac_secret, issuer, client_id, access_token)
            request.registry.cache.set(cache_key, True, ttl=ttl)

    # The IdP response is forwarded to the client in the querystring/location hash.
    # (eg. callback=`http://localhost:3000/#tokens=`)
    token_info = resp.text.encode("utf-8")
    encoded_token = base64.b64encode(token_info)
    redirect = callback + urllib.parse.quote(encoded_token.decode("utf-8"))
    raise httpexceptions.HTTPTemporaryRedirect(redirect)


def is_valid_id_token(id_token: str, oid_config: dict[str, Any], client_id: str) -> bool:
    """Validate the ID token obtained from the token endpoint (OpenID Connect Core 3.1.3.7)."""
    try:
        jwks_client = jwt.PyJWKClient(oid_config["jwks_uri"])
        signing_key = jwks_client.get_signing_key_from_jwt(id_token)
        claims = jwt.decode(
            id_token,
            signing_key.key,
            algorithms=[signing_key.algorithm_name],
            issuer=oid_config["issuer"],
            audience=str(client_id),
        )
    except (KeyError, jwt.PyJWTError) as e:
        logger.debug("Invalid ID token (%s)", e)
        return False
    return str(claims.get("azp", client_id)) == str(client_id)
