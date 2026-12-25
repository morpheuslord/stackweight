"""What a Kubernetes cluster does with the objects in a stack.

The parsers turn manifests, Kustomize overlays, Helm charts and the Terraform ``kubernetes``
provider into resources of the provider ``kubernetes``. The modules here read those
resources: which cluster they run on (:mod:`.binding`), what a node leaves for pods
(:mod:`.nodes`), how many pods an autoscaler keeps (:mod:`.replicas`), how many nodes those
pods need (:mod:`.packing`) and what each workload's share of the nodes costs
(:mod:`.fitting`).
"""
