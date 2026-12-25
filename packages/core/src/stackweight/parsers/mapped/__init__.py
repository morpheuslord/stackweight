"""Turn declared resources of any template format into canonical resources, from mapping files.

CloudFormation, ARM and Bicep describe resources as a type name and a tree of properties.
Each has a mapping file that says which canonical (Terraform) type a source type becomes and
where each attribute comes from; :mod:`.build` applies it.
"""
