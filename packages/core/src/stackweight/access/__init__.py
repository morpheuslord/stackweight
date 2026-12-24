"""Who can reach each resource and what each compute role may do, read from the code."""

from stackweight.access.build import access_map
from stackweight.access.model import AccessMap, Finding, Origin, PathCheck, Permission, Reach

__all__ = ["AccessMap", "Finding", "Origin", "PathCheck", "Permission", "Reach", "access_map"]
