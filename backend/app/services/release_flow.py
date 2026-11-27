"""Compatibility re-export: release workflow lives in the pipeline/domain layer."""
from app.pipeline.release_flow import (  # noqa: F401
    ReleaseFlow,
    content_fingerprint,
    release_flow,
)
