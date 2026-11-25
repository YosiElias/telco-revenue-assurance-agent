from __future__ import annotations

import uvicorn


def run() -> None:
    uvicorn.run("telco_api.app:app", host="0.0.0.0", port=8000)
