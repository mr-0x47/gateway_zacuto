from __future__ import annotations

import pytest

from gateway.settings import GatewaySettings


def test_config_requires_unique_backend_ids() -> None:
    settings = GatewaySettings.model_validate(
        {
            "backends": [
                {"id": "gpu", "url": "http://one:8000"},
                {"id": "gpu", "url": "http://two:8000"},
            ]
        }
    )
    with pytest.raises(ValueError, match="unique"):
        settings.validate_unique_backends()


def test_public_config_redacts_api_keys() -> None:
    settings = GatewaySettings.model_validate(
        {"backends": [{"id": "gpu", "url": "http://one:8000", "api_key": "secret"}]}
    )
    public = settings.public_dict()
    assert public["backends"][0]["api_key"] == "***"  # type: ignore[index]
