"""Main entry point"""

import logging
import tempfile
from importlib.metadata import version as get_version
from typing import Any

from dockerflow import logging as dockerflow_logging
from pyramid.config import Configurator
from pyramid.request import Request
from pyramid.settings import aslist

from kinto.core import errors, events
from kinto.core.cornice import Service as CorniceService
from kinto.core.initialization import (  # NOQA
    initialize,
    install_middlewares,
    load_default_settings,
)
from kinto.core.types import Configurator as KintoConfigurator
from kinto.core.types import Request as KintoRequest
from kinto.core.utils import (
    current_resource_name,
    current_service,
    deprecated_effective_principals,
    follow_subrequest,
    log_context,
    prefixed_principals,
    prefixed_userid,
)


logger = logging.getLogger(__name__)

__all__ = ["initialize", "load_default_settings", "Service"]

# Module version, as defined in PEP-0396.
__version__ = get_version("kinto")

DEFAULT_SETTINGS = {
    "backoff": None,
    "backoff_percentage": None,
    "batch_max_requests": 25,
    "cache_backend": "",
    "cache_hosts": "",
    "cache_url": "",
    "cache_prefix": "",
    "cache_max_size_bytes": 524288,
    "cors_origins": "*",
    "cors_max_age_seconds": 3600,
    "eos": None,
    "eos_message": None,
    "eos_url": None,
    "explicit_permissions": True,
    "error_info_link": "https://github.com/Kinto/kinto/issues/",
    "http_host": None,
    "http_scheme": None,
    "id_generator": "kinto.core.storage.generators.UUID4",
    "includes": "",
    "initialization_sequence": (
        "kinto.core.initialization.setup_request_bound_data",
        "kinto.core.initialization.setup_json_serializer",
        "kinto.core.initialization.restrict_http_methods_if_readonly",
        "kinto.core.initialization.setup_csp_headers",
        "kinto.core.initialization.setup_logging",
        "kinto.core.initialization.setup_storage",
        "kinto.core.initialization.setup_permission",
        "kinto.core.initialization.setup_cache",
        "kinto.core.initialization.setup_requests_scheme",
        "kinto.core.initialization.setup_version_redirection",
        "kinto.core.initialization.setup_deprecation",
        "kinto.core.initialization.setup_authentication",
        "kinto.core.initialization.setup_backoff",
        "kinto.core.initialization.setup_sentry",
        "kinto.core.initialization.setup_listeners",
        "kinto.core.initialization.setup_metrics",
        "kinto.core.events.setup_transaction_hook",
    ),
    "event_listeners": "",
    "json_renderer": "ultrajson",
    "heartbeat_timeout_seconds": 10,
    "newrelic_config": None,
    "newrelic_env": "dev",
    "paginate_by": None,
    "pagination_token_validity_seconds": 10 * 60,
    "permission_backend": "",
    "permission_url": "",
    "profiler_dir": tempfile.gettempdir(),
    "profiler_enabled": False,
    "project_docs": "",
    "project_name": "",
    "project_version": "",
    "readonly": False,
    "root_cache_expires_seconds": 86400,
    "retry_after_seconds": 30,
    "version_prefix_redirect_ttl_seconds": -1,
    "settings_prefix": "",
    "sentry_dsn": None,
    "sentry_env": None,
    "sentry_breadcrumbs_min_level": logging.DEBUG,
    "sentry_events_min_level": logging.WARNING,
    "statsd_backend": "kinto.core.statsd",
    "statsd_prefix": "kinto.core",
    "statsd_url": None,
    "metrics_matchdict_fields": [],
    "storage_backend": "",
    "storage_url": "",
    "storage_max_fetch_size": 10000,
    "tm.annotate_user": False,  # Do annotate transactions with the user-id.
    "transaction_per_request": True,
    "userid_hmac_secret": "",
    "default_bucket_hmac_secret": "",
    "version_json_path": "version.json",
    "version_prefix_redirect_enabled": True,
    "trailing_slash_redirect_enabled": True,
    "trailing_slash_redirect_ttl_seconds": 3600,
    "multiauth.groupfinder": "kinto.core.authorization.groupfinder",
    "multiauth.policies": "",
    "multiauth.policy.basicauth.use": "kinto.core.authentication.BasicAuthAuthenticationPolicy",
    "multiauth.authorization_policy": "kinto.core.authorization.AuthorizationPolicy",
}


class Service(CorniceService):
    """Subclass of the default cornice service.

    This is useful in order to attach specific behaviours without monkey
    patching the default cornice service (which would impact other uses of it)
    """

    default_cors_headers = ("Backoff", "Retry-After", "Alert", "Content-Length", "Content-Type")

    def error_handler(self, request: Request) -> Any:
        return errors.json_error_handler(request)

    @classmethod
    def init_from_settings(cls, settings: dict) -> None:
        cls.renderer = settings["json_renderer"]
        cls.cors_origins = tuple(aslist(settings["cors_origins"]))
        cors_max_age = settings["cors_max_age_seconds"]
        cls.cors_max_age = int(cors_max_age) if cors_max_age not in (None, "") else None


class JsonLogFormatter(dockerflow_logging.MozlogFormatter):
    logger_name = "kinto"

    @classmethod
    def init_from_settings(cls, settings: dict) -> None:
        cls.logger_name = settings["project_name"]

    def __init__(
        self, fmt: str | None = None, datefmt: str | None = None, style: str = "%"
    ) -> None:
        # Do not let mozilla-cloud-services-logger constructor to improperly
        # use style as the logger_name.
        # See https://github.com/mozilla/mozilla-cloud-services-logger/issues/3
        logger_name = self.logger_name
        super().__init__(fmt, datefmt, style)
        self.logger_name = logger_name


class StreamHandlerWithRequestID(logging.StreamHandler):
    """
    A custom StreamHandler that adds the Dockerflow's `RequestIdLogFilter`.

    Defining a custom handler seems to be the only way to bypass the fact that
    ``logging.config.fileConfig()`` does not load filters from ``.ini`` files.
    """

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        filter_ = dockerflow_logging.RequestIdLogFilter()
        self.addFilter(filter_)


def get_user_info(request: KintoRequest) -> dict:
    # Default user info (shown in hello view for example).
    user_info = {
        "id": request.prefixed_userid,
        "principals": request.prefixed_principals,
    }
    if hasattr(request, "get_user_profile"):
        user_info["profile"] = request.get_user_profile()  # ty: ignore[not-callable]
    return user_info


def includeme(config: Configurator) -> None:
    settings = config.get_settings()

    # Heartbeat registry.
    config.registry.heartbeats = {}  # ty: ignore[invalid-assignment]

    # Public settings registry.
    config.registry.public_settings = {  # ty: ignore[invalid-assignment]
        "batch_max_requests",
        "readonly",
        "explicit_permissions",
    }

    # Directive to declare arbitrary API capabilities.
    def add_api_capability(
        config: KintoConfigurator, identifier: str, description: str = "", url: str = "", **kw
    ) -> None:
        existing = config.registry.api_capabilities.get(identifier)
        if existing:
            error_msg = "The '{}' API capability was already registered ({})."
            raise ValueError(error_msg.format(identifier, existing))

        capability = dict(description=description, url=url, **kw)
        config.registry.api_capabilities[identifier] = capability

    config.add_directive("add_api_capability", add_api_capability)
    config.registry.api_capabilities = {}  # ty: ignore[invalid-assignment]

    # Directive for plugins to declare schema migrations.
    from kinto.core.migrations import IMigratable

    def add_migration(config: KintoConfigurator, migration: Any) -> None:
        config.registry.registerUtility(migration, IMigratable, name=migration.name)

    config.add_directive("add_migration", add_migration)

    # Resource events helpers.
    config.add_request_method(events.get_resource_events, name="get_resource_events")
    config.add_request_method(events.notify_resource_event, name="notify_resource_event")

    # Setup cornice.
    config.include("kinto.core.cornice")

    # Setup cornice api documentation
    config.include("kinto.core.cornice_swagger")

    # Per-request transaction.
    config.include("pyramid_tm")

    # Add CORS settings to the base kinto.core Service class.
    Service.init_from_settings(settings)

    # Use the project name as the main logger name (Logger field in MozLog).
    JsonLogFormatter.init_from_settings(settings)

    # Setup components.
    for step in aslist(settings["initialization_sequence"]):
        step_func = config.maybe_dotted(step)
        step_func(config)

    # Custom helpers.
    config.add_request_method(log_context)
    config.add_request_method(follow_subrequest)
    config.add_request_method(prefixed_userid, property=True)
    config.add_request_method(prefixed_principals, reify=True)
    config.add_request_method(
        deprecated_effective_principals, name="effective_principals", property=True
    )
    config.add_request_method(get_user_info, name="get_user_info")
    config.add_request_method(current_resource_name, reify=True)
    config.add_request_method(current_service, reify=True)
    config.commit()

    # Include plugins after init, unlike pyramid includes.
    includes = aslist(settings["includes"])
    for app in includes:
        config.include(app)

    # # Show settings to output.
    # for key, value in settings.items():
    #     logger.info('Using {} = {}'.format(key, value))

    # Scan views.
    config.scan("kinto.core.views")

    # Give sign of life.
    msg = "Running {project_name} {project_version}."
    logger.info(msg.format_map(settings))
