# Contributing to the Irrigation Management service

The service analyses soil moisture readings and works out reference evapotranspiration (ETo) for OpenAgri, so
changes are kept small, tested and easy to review.

## Where

Open issues and pull requests at `openagri-eu/OpenAgri-IrrigationManagement`, against `main`. Work from there is
passed on to the long-term copy at `agstack/OpenAgri-IrrigationManagement` through pull requests.

Please report security problems privately as described in [SECURITY.md](SECURITY.md), never in a public issue.
Everyone taking part is expected to follow the [code of conduct](CODE_OF_CONDUCT.md).

## Setting up

You need Python 3.12 and, for psycopg2, the PostgreSQL client headers (`libpq-dev` on Debian and Ubuntu).

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt -c requirements-lock.txt
cp .env.example .env    # then fill in at least the database settings and JWT_KEY
```

The README explains the settings and how to run the service with `compose.yaml`.

## Before you open a pull request

GitHub runs these checks on every push and pull request (`.github/workflows/tests.yml`); run them first:

```bash
pip install ruff==0.17.6
ruff check .
python -m pytest app/tests
```

- Add or change tests with the behaviour you change, in `app/tests`. The tests use an in-memory SQLite database
  and replace GateKeeper, Farm Calendar and the other outside services with fakes, so they need nothing running.
- A model change needs its migration in `alembic/versions`, made with `alembic revision --autogenerate`.
- Keep settings in the environment (`app/core/config.py` reads them); document a new one in `.env.example` and
  the README.
- To upgrade a package, change it in `requirements.txt` and `requirements-lock.txt` together (Dependabot's pull requests do
  this for you).
- Write commit messages as one short line that says what changes and why.

## Licence

The service is licensed under the Apache License 2.0. By contributing you agree that your contribution is
licensed under the same terms.
