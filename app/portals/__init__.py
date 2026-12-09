"""Job portal plugins package."""

from app.portals.registry import PORTAL_REGISTRY, PortalSpec, get_portal_spec, list_all_portal_specs

__all__ = ["PORTAL_REGISTRY", "PortalSpec", "get_portal_spec", "list_all_portal_specs"]
