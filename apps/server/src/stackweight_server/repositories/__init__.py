"""Repositories: one class per aggregate, each wrapping an ``AsyncSession``.

Repositories add and flush but never commit; the caller owns the transaction.
"""
