# Contributing to Champions League Analytics

Thanks for helping improve the dashboard.

## Before you start

- Search existing issues first, and open an issue for larger changes before writing code.
- Keep changes focused: one fix or feature per pull request.
- Date any data claim. Injury and availability data goes stale quickly, so say when it was checked and label stale records rather than presenting them as current.

## Local setup

```bash
python -m pip install -r requirements.txt
python run.py
```

## Checks

Install the dev requirements and run the test suite before opening a pull request:

```bash
python -m pip install -r requirements-dev.txt
python -m pytest
```

## Pull requests

- Describe what changed and why, and link the related issue.
- For model or projection changes, explain the inputs and show the effect on a sample XI.
- Include a screenshot for visible dashboard changes.
