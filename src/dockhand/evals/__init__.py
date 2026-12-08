"""Evals: run the real agents on warehouse situations with known answers, and score them.

Tests check that the harness's code works, with a scripted fake model. Evals check that the
agent reaches the right conclusion, with the real model. See docs/evals.md.

- scenarios.py: read scenario files (a situation plus its answer key)
- setup.py: how an agent plugs into evals (EvalAgent), and the list of agents with evals
- receiving.py, inventory.py, fulfillment.py: each agent's scenario checks, and loading a
  scenario into the warehouse tables
- scoring.py: compare the agent's structured findings with the answer key
- runner.py: run scenarios and collect a report
- __main__.py: the command line, with its own database and budget
"""
