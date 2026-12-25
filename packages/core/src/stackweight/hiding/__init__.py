"""Keep passwords, tokens and other secrets out of everything a parse writes down.

- :mod:`stackweight.hiding.names` tells which settings hold a secret by their name.
- :mod:`stackweight.hiding.values` replaces secret values, on their own and inside texts.
- :mod:`stackweight.hiding.scripts` replaces start scripts by what the estimate needs of them.
- :mod:`stackweight.hiding.stack` applies all of it to a whole parsed stack.
"""
