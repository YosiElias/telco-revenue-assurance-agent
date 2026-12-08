"""The backend API package: the FastAPI app factory and its public surface.

The frontend unit consumes this package through ``packages/api/API.md``
(the route map per ``contracts/openapi.yaml``) and
:func:`api.fake.create_fake_app` for contract tests. The application itself
is built by :func:`create_app` and served with
``uvicorn api.main:create_app --factory`` — settings are validated at
startup, never at import.
"""

from api.config import ApiSettings, normalize_ogx_base_url
from api.fake import create_fake_app
from api.main import create_app

__all__ = [
    "ApiSettings",
    "create_app",
    "create_fake_app",
    "normalize_ogx_base_url",
]
