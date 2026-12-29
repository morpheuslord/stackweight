# Price corrections

One file for each price that was wrong and is right now: the case, what the provider's page says, and the
rows of the official price list it comes from. The tests price every file again, so that no corrected
price goes wrong a second time.

[How to fix a price](https://morpheuslord.github.io/stackweight/catalog/fix-a-price/) explains the format. Check a
file with `uv run stackweight report fix FILE --official`.
