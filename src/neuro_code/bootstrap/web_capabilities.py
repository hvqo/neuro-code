"""Web-fetch and web-search capability resolution owned by bootstrap.

负责解析绑定级的 Web Fetch / Web Search 执行路径、回退后端以及对应的 Provider 裁剪配置.
"""

from __future__ import annotations

import os
from collections.abc import Collection, Sequence
from contextlib import suppress
from dataclasses import dataclass, replace

from neuro_code.application.ports.configuration import AppConfig, ProviderProfile
from neuro_code.application.ports.model import (
    CapabilityStatus,
    ModelCapability,
    ModelCapabilitySet,
    ModelProvider,
)
from neuro_code.application.ports.routing import ModelRoute, RuntimeRole
from neuro_code.application.ports.runtime_capabilities import (
    RuntimeSearchProviderOption,
    RuntimeWebCapabilityInspection,
    WebSearchAvailability,
    WebSearchUnavailableReason,
)
from neuro_code.application.ports.web_fetch import (
    WebFetchExecutionPath,
    WebFetchMode,
    resolve_web_fetch_path,
)
from neuro_code.application.ports.web_search import (
    WebSearchExecutionPath,
    WebSearchMode,
    WebSearchRouteKind,
    resolve_web_search_path,
)
from neuro_code.application.web_fetch.service import WebFetchService
from neuro_code.application.web_search.service import WebSearchService
from neuro_code.bootstrap.factories import ProviderFactory
from neuro_code.infrastructure.providers.hosted_web_search import (
    RoutedHostedWebSearchBackend,
    RoutedWebSearchBackendResolver,
)
from neuro_code.infrastructure.tools.registry import ToolRegistry
from neuro_code.infrastructure.tools.web_fetch import WebFetchTool
from neuro_code.infrastructure.tools.web_search import WebSearchTool
from neuro_code.infrastructure.web_fetch.local import LocalWebFetcher
from neuro_code.infrastructure.web_search.brave import BraveWebSearchBackend
from neuro_code.shared.errors import ConfigurationError

_HOSTED_SEARCH_TOOLS = frozenset({"web_search", "google_search"})
_HOSTED_FETCH_TOOLS = frozenset({"web_fetch", "url_context"})
_HOSTED_CLIENT_EXCLUSIONS = frozenset({"web_search", "google_search", "url_context"})


def _without_main_builtin_tools(config: AppConfig, excluded: frozenset[str]) -> AppConfig:
    route = config.main_route
    names = {route.provider_profile, *route.fallback_profiles}
    profiles = dict(config.providers)
    changed = False
    for name in names:
        profile = profiles.get(name)
        if profile is None or not (excluded & set(profile.builtin_tools)):
            continue
        profiles[name] = replace(
            profile,
            builtin_tools=tuple(
                tool_name for tool_name in profile.builtin_tools if tool_name not in excluded
            ),
        )
        changed = True
    return replace(config, providers=profiles) if changed else config


def without_main_inline_web_search(config: AppConfig) -> AppConfig:
    """Disable only MAIN hosted search for explicit sidecar/disabled modes."""

    return _without_main_builtin_tools(config, _HOSTED_SEARCH_TOOLS)


def without_main_inline_web_fetch(config: AppConfig) -> AppConfig:
    """Disable only MAIN hosted fetch tools for local/disabled modes."""

    return _without_main_builtin_tools(config, _HOSTED_FETCH_TOOLS)


def _profile_has_search_credentials(profile: ProviderProfile) -> bool:
    """Check an already configured profile without exposing credential data."""

    if not profile.available:
        return False
    try:
        profile.api_key(os.environ)
    except ConfigurationError:
        return False
    return True


def _automatic_search_route(config: AppConfig) -> ModelRoute | None:
    """Pick the first executable, trusted hosted-search profile deterministically."""

    resolver = RoutedWebSearchBackendResolver(config)
    main_profiles = {config.main_route.provider_profile, *config.main_route.fallback_profiles}
    candidates = tuple(
        sorted(
            config.providers.values(),
            key=lambda profile: (profile.name.casefold(), profile.name),
        )
    )
    for profile in candidates:
        if profile.name in main_profiles or not _profile_has_search_credentials(profile):
            continue
        route = ModelRoute(RuntimeRole.WEB_SEARCH, profile.name, profile.model)
        if resolver.resolve(route) is not None:
            return route
    return None


def _available_search_provider_options(
    config: AppConfig,
    *,
    allowed: bool,
) -> tuple[RuntimeSearchProviderOption, ...]:
    """Project only credentialed profiles with a trusted executable Search backend."""

    if not allowed:
        return ()
    resolver = RoutedWebSearchBackendResolver(config)
    options: list[RuntimeSearchProviderOption] = []
    for profile in sorted(
        config.providers.values(),
        key=lambda item: (item.name.casefold(), item.name),
    ):
        if not _profile_has_search_credentials(profile):
            continue
        route = ModelRoute(RuntimeRole.WEB_SEARCH, profile.name, profile.model)
        if resolver.resolve(route) is None:
            continue
        options.append(RuntimeSearchProviderOption(profile.name, profile.model))
        if len(options) >= 64:
            break
    return tuple(options)


def _credentialed_search_route(config: AppConfig, route: ModelRoute) -> ModelRoute | None:
    """Keep configured route order while excluding profiles without usable credentials."""

    candidates = tuple(
        name
        for name in (route.provider_profile, *route.fallback_profiles)
        if (profile := config.providers.get(name)) is not None
        and _profile_has_search_credentials(profile)
    )
    if not candidates:
        return None
    primary = candidates[0]
    model = route.model if primary == route.provider_profile else config.providers[primary].model
    return ModelRoute(
        role=RuntimeRole.WEB_SEARCH,
        provider_profile=primary,
        model=model,
        fallback_profiles=candidates[1:],
    )


@dataclass(frozen=True, slots=True)
class ResolvedWebCapabilities:
    """Provider instance, optional web tools, and capability metadata for one binding."""

    provider: ModelProvider
    inspection: RuntimeWebCapabilityInspection
    fetch_tool: WebFetchTool | None
    search_tool: WebSearchTool | None

    def register_tools(self, registry: ToolRegistry) -> None:
        if self.fetch_tool is not None:
            registry.register(self.fetch_tool)
        if self.search_tool is not None:
            registry.register(self.search_tool)


def resolve_web_capabilities(
    *,
    selected_config: AppConfig,
    provider_factory: ProviderFactory,
    failover: bool,
    base_tool_names: Collection[str],
    allowed_tool_names: Collection[str] | None,
) -> ResolvedWebCapabilities:
    """Resolve MAIN provider plus Web Fetch / Web Search tools with at most one rebuild."""

    provider_config = selected_config
    if selected_config.web_search_mode in {WebSearchMode.DISABLED, WebSearchMode.SIDECAR}:
        provider_config = without_main_inline_web_search(provider_config)
    if selected_config.web_fetch_mode in {WebFetchMode.DISABLED, WebFetchMode.LOCAL}:
        provider_config = without_main_inline_web_fetch(provider_config)

    provider = provider_factory(provider_config, failover)
    provider_capabilities = getattr(
        provider,
        "capabilities",
        ModelCapabilitySet.all_unknown(),
    )
    inline_fetch_supported = (
        isinstance(provider_capabilities, ModelCapabilitySet)
        and provider_capabilities.status(ModelCapability.HOSTED_WEB_FETCH)
        is CapabilityStatus.SUPPORTED
    )
    fetch_path = resolve_web_fetch_path(
        selected_config.web_fetch_mode,
        inline_supported=inline_fetch_supported,
    )
    if fetch_path is WebFetchExecutionPath.UNAVAILABLE:
        raise ConfigurationError(
            "inline web fetch was explicitly requested but MAIN does not have "
            "an explicitly supported hosted-fetch capability"
        )

    client_tool_names = tuple(
        name for name in base_tool_names if name not in _HOSTED_CLIENT_EXCLUSIONS
    )
    fetch_allowed = allowed_tool_names is None or "web_fetch" in allowed_tool_names
    if fetch_path is WebFetchExecutionPath.LOCAL and fetch_allowed:
        client_tool_names += ("web_fetch",)

    search_allowed = allowed_tool_names is None or "web_search" in allowed_tool_names
    inline_supported = (
        provider_capabilities.supports(ModelCapability.HOSTED_WEB_SEARCH)
        and search_allowed
        and (
            not client_tool_names
            or provider_capabilities.supports(ModelCapability.MIXED_HOSTED_AND_CLIENT_TOOLS)
        )
        if isinstance(provider_capabilities, ModelCapabilitySet)
        else False
    )

    search_config = selected_config
    explicit_search_route = selected_config.web_search_route
    search_route = explicit_search_route
    if (
        selected_config.web_search_mode is WebSearchMode.AUTO
        and not inline_supported
        and search_allowed
        and search_route is None
    ):
        search_route = _automatic_search_route(selected_config)
        if search_route is not None:
            search_config = replace(
                selected_config,
                routes={
                    **selected_config.routes,
                    RuntimeRole.WEB_SEARCH: search_route,
                },
            )

    search_resolver = RoutedWebSearchBackendResolver(search_config)
    search_providers = _available_search_provider_options(
        selected_config,
        allowed=search_allowed,
    )
    search_api_backend: BraveWebSearchBackend | None = None
    if selected_config.search_api_key is not None:
        with suppress(ValueError):
            search_api_backend = BraveWebSearchBackend(selected_config.search_api_key)

    sidecar_candidates = []
    main_route = selected_config.main_route
    search_route_names = (
        set()
        if search_route is None
        else {search_route.provider_profile, *search_route.fallback_profiles}
    )
    if (
        search_allowed
        and selected_config.web_search_mode not in {WebSearchMode.DISABLED, WebSearchMode.INLINE}
        and not inline_supported
        and main_route.provider_profile not in search_route_names
        and _profile_has_search_credentials(selected_config.providers[main_route.provider_profile])
    ):
        main_search_backend = search_resolver.resolve_provider_adapter(
            main_route.provider_profile,
            model=main_route.model,
        )
        if main_search_backend is not None:
            sidecar_candidates.append(main_search_backend)

    credentialed_search_route = (
        _credentialed_search_route(search_config, search_route)
        if search_route is not None
        else None
    )
    if credentialed_search_route is not None:
        configured_search_backend = search_resolver.resolve(credentialed_search_route)
        if configured_search_backend is not None:
            sidecar_candidates.append(configured_search_backend)

    use_brave_fallback = (
        search_api_backend is not None
        and search_allowed
        and selected_config.web_search_mode not in {WebSearchMode.DISABLED, WebSearchMode.INLINE}
    )
    execution_path = resolve_web_search_path(
        selected_config.web_search_mode,
        inline_supported=inline_supported,
        sidecar_available=bool(sidecar_candidates) and search_allowed,
        search_api_available=use_brave_fallback,
    )
    if (
        selected_config.web_search_mode is WebSearchMode.INLINE
        and execution_path is WebSearchExecutionPath.UNAVAILABLE
    ):
        raise ConfigurationError(
            "inline web search was explicitly requested but MAIN does not have "
            "an explicitly supported hosted-search capability"
        )

    search_backend: RoutedHostedWebSearchBackend | None = None
    if execution_path in {
        WebSearchExecutionPath.SIDECAR_HOSTED,
        WebSearchExecutionPath.SEARCH_API,
    }:
        search_candidates = list(sidecar_candidates)
        if use_brave_fallback and search_api_backend is not None:
            search_candidates.append(search_api_backend)
        if search_candidates:
            search_backend = RoutedHostedWebSearchBackend(search_candidates)

    # Rebuild the provider at most once when AUTO discovered that MAIN must
    # drop inline hosted fetch and/or search tools.
    final_provider_config = provider_config
    if (
        fetch_path is WebFetchExecutionPath.LOCAL
        and selected_config.web_fetch_mode is WebFetchMode.AUTO
    ):
        final_provider_config = without_main_inline_web_fetch(final_provider_config)
    if (
        selected_config.web_search_mode is WebSearchMode.AUTO
        and execution_path is not WebSearchExecutionPath.INLINE_HOSTED
    ):
        final_provider_config = without_main_inline_web_search(final_provider_config)
    if final_provider_config != provider_config:
        if search_config is not selected_config:
            final_provider_config = replace(final_provider_config, routes=search_config.routes)
        provider = provider_factory(final_provider_config, failover)

    fetch_tool: WebFetchTool | None = None
    if fetch_path is WebFetchExecutionPath.LOCAL and fetch_allowed:
        redactions = selected_config.redaction_values(os.environ)
        fetch_tool = WebFetchTool(
            WebFetchService(
                LocalWebFetcher(redaction_values=redactions),
                redaction_values=redactions,
            )
        )

    search_tool: WebSearchTool | None = None
    if (
        execution_path
        in {
            WebSearchExecutionPath.SIDECAR_HOSTED,
            WebSearchExecutionPath.SEARCH_API,
        }
        and search_allowed
    ):
        if search_backend is None:
            raise RuntimeError("resolved Web Search path has no executable backend")
        search_tool = WebSearchTool(
            WebSearchService(
                search_config,
                search_resolver,
                direct_backend=search_backend,
                redaction_values=search_config.redaction_values(os.environ),
            )
        )

    inspection = _build_web_capability_inspection(
        selected_config=selected_config,
        search_config=search_config,
        explicit_search_route=explicit_search_route,
        execution_path=execution_path,
        fetch_path=fetch_path,
        search_allowed=search_allowed,
        search_providers=search_providers,
        sidecar_candidates=sidecar_candidates,
        search_backend=search_backend,
        use_brave_fallback=use_brave_fallback,
    )
    return ResolvedWebCapabilities(
        provider=provider,
        inspection=inspection,
        fetch_tool=fetch_tool,
        search_tool=search_tool,
    )


def _build_web_capability_inspection(
    *,
    selected_config: AppConfig,
    search_config: AppConfig,
    explicit_search_route: ModelRoute | None,
    execution_path: WebSearchExecutionPath,
    fetch_path: WebFetchExecutionPath,
    search_allowed: bool,
    search_providers: tuple[RuntimeSearchProviderOption, ...],
    sidecar_candidates: Sequence[object],
    search_backend: RoutedHostedWebSearchBackend | None,
    use_brave_fallback: bool,
) -> RuntimeWebCapabilityInspection:
    if execution_path is WebSearchExecutionPath.DISABLED:
        return RuntimeWebCapabilityInspection(
            WebSearchAvailability.DISABLED,
            WebSearchExecutionPath.DISABLED,
            fetch_path=fetch_path,
            search_providers=search_providers,
        )
    if execution_path is WebSearchExecutionPath.UNAVAILABLE:
        reason = (
            WebSearchUnavailableReason.TOOL_NOT_ALLOWED
            if not search_allowed
            else WebSearchUnavailableReason.MAIN_CAPABILITY_UNSUPPORTED
            if selected_config.web_search_mode is WebSearchMode.INLINE
            else WebSearchUnavailableReason.CONFIGURED_ROUTE_UNAVAILABLE
            if explicit_search_route is not None
            else WebSearchUnavailableReason.NO_COMPATIBLE_PROVIDER
        )
        return RuntimeWebCapabilityInspection(
            WebSearchAvailability.UNAVAILABLE,
            WebSearchExecutionPath.UNAVAILABLE,
            reason,
            fetch_path=fetch_path,
            search_providers=search_providers,
        )

    route_kind = WebSearchRouteKind.NATIVE
    search_fallback: str | None = None
    if execution_path is WebSearchExecutionPath.SEARCH_API:
        if sidecar_candidates:
            if search_backend is None:
                raise RuntimeError("resolved Search Router path has no executable backend")
            search_profile_name = search_backend.provider_profile
            search_model_name = search_backend.model
            route_kind = getattr(search_backend, "route_kind", WebSearchRouteKind.NATIVE)
            search_fallback = "Brave Search"
        else:
            search_profile_name = "Brave Search"
            search_model_name = BraveWebSearchBackend.model
            route_kind = WebSearchRouteKind.EXTERNAL_FALLBACK
    elif execution_path is WebSearchExecutionPath.SIDECAR_HOSTED:
        if search_backend is None:
            raise RuntimeError("resolved sidecar path has no executable backend")
        search_profile_name = search_backend.provider_profile
        search_model_name = search_backend.model
        route_kind = getattr(search_backend, "route_kind", WebSearchRouteKind.NATIVE)
        if use_brave_fallback:
            search_fallback = "Brave Search"
    else:
        active_search_route = search_config.main_route
        search_profile_name = active_search_route.provider_profile
        search_model_name = active_search_route.model
        route_kind = WebSearchRouteKind.NATIVE

    return RuntimeWebCapabilityInspection(
        WebSearchAvailability.AVAILABLE,
        execution_path,
        search_profile=search_profile_name,
        search_model=search_model_name,
        search_route_kind=route_kind,
        search_fallback=search_fallback,
        fetch_path=fetch_path,
        search_providers=search_providers,
    )


__all__ = [
    "ResolvedWebCapabilities",
    "resolve_web_capabilities",
    "without_main_inline_web_fetch",
    "without_main_inline_web_search",
]
