"""The software factory page (decision 0040): a picture of the factory at work.

The factory itself runs on GitHub (spec issues, labels, Actions workflows and pull requests,
docs/software-factory.md). This package only reads that public activity and arranges it:

- github.py   reads the GitHub REST API, read-only, from one fixed address
- board.py    plain functions: which column each spec or pull request is in, what each
              factory agent is doing, and the week's totals
- snapshot.py gathers what board.py needs and keeps the result for a minute, so any number
              of visitors cost the same few GitHub calls
"""
