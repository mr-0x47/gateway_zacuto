"""Backward-friendly configuration exports."""

from gateway.settings import GatewaySettings, load_settings

__all__ = ["GatewaySettings", "load_settings"]
