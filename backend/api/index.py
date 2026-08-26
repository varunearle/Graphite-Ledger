"""
Vercel serverless entrypoint.
Vercel's Python runtime detects the `app` ASGI instance exported here and
serves it directly — no uvicorn needed in production. Locally you still run
`uvicorn main:app --reload` from backend/ as before; this file only matters
for the Vercel deploy.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from main import app

__all__ = ["app"]
