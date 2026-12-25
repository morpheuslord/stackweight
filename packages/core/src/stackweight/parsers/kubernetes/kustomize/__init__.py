"""Build Kustomize overlays: read, patch and rename objects without running ``kustomize``."""

from stackweight.parsers.kubernetes.kustomize.build import build_overlay

__all__ = ["build_overlay"]
