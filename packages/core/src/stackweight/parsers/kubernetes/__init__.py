"""Reads Kubernetes: plain manifests, Kustomize overlays and Helm charts.

Every form ends as the same list of objects (:mod:`.objects`), which :mod:`.build` turns into
resources and :mod:`.links` joins with edges. Nothing is run: templates and overlays are
evaluated by Stackweight's own bounded code, and only files inside the stack are read.
"""
