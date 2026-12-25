"""Read AWS CloudFormation templates, SAM templates and synthesised CDK apps.

Templates are only read: every intrinsic function is evaluated here on plain data, no macro
or transform runs, and nothing is fetched. :mod:`.loader` turns a file into plain data,
:mod:`.evaluator` works out its values, :mod:`.stacks` follows nested stacks and exports, and
:mod:`.parser` hands the result to the shared mapping engine
(:mod:`stackweight.parsers.mapped`).
"""
