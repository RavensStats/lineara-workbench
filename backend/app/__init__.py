"""ASE FastAPI application, imported from the repository root."""

from backend.app.model_integrity import harden_environment

# Before any module imports Ultralytics, which reads these at import time.
harden_environment()
