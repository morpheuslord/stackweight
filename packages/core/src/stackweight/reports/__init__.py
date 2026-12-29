"""Reports of a wrong price, from the form on GitHub to a tested correction.

- :mod:`stackweight.reports.case` rebuilds the resource that a report is about.
- :mod:`stackweight.reports.forms` knows the issue forms: their questions, and how to read them.
- :mod:`stackweight.reports.private` keeps names, accounts and secrets out of what is written.
- :mod:`stackweight.reports.official` reads the price lists a case needs, and only those.
- :mod:`stackweight.reports.check` compares a report with the official price list.
- :mod:`stackweight.reports.correction` is the file that proves a correction.
- :mod:`stackweight.reports.bill` reads a comparison with a real bill.
- :mod:`stackweight.reports.fill` writes a report about a resource of a real stack.

Everything a report says is taken as hostile: it is read as plain data with limits, no address in
it is ever opened, and what is said back is quoted.
"""
