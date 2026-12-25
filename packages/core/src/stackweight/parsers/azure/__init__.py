"""Read Azure Resource Manager templates and Bicep files.

Both languages describe the same thing, a deployment, so both are read into one model
(:mod:`.template`) whose expressions share one syntax tree (:mod:`.nodes`). One evaluator
(:mod:`.evaluator`, :mod:`.deployment`) works out every value that does not need Azure, and
:mod:`.build` turns the declared resources into canonical ones through the mapping files in
``catalog/data/arm``. Nothing in a template is ever run, and no file outside the stack is read.
"""
