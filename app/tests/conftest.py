"""
Shared set-up for the tests.

The settings are read from the environment, so every required one gets a harmless default here (values
already set, e.g. from .env, are kept). Nothing connects to a database, GateKeeper or another service:
outside calls are replaced in the tests themselves. Modules are imported the way the service imports
them, from the app directory.

Run from the repository root, with requirements.txt installed (for example in the service's image):

    python -m pytest app/tests
"""
import os
import sys

TEST_ENVIRONMENT = {
    "POSTGRES_USER": "test",
    "POSTGRES_PASSWORD": "test",
    "POSTGRES_DB": "test",
    "POSTGRES_HOST": "localhost",
    "POSTGRES_PORT": "5432",
    "ACCESS_TOKEN_EXPIRATION_TIME": "60",
    "REFRESH_TOKEN_EXPIRATION_TIME": "800",
    "JWT_KEY": "test-key",
    "JWT_ALGORITHM": "HS256",
    "SERVICE_PORT": "8005",
    "SERVICE_NAME": "irrigation",
    "USING_GATEKEEPER": "True",
    "GATEKEEPER_BASE_URL": "http://gatekeeper.test",
    "GATEKEEPER_USERNAME": "test",
    "GATEKEEPER_PASSWORD": "test",
    "USING_FRONTEND": "False",
    "CORS_ORIGINS": '["http://localhost"]',
}

for key, value in TEST_ENVIRONMENT.items():
    os.environ.setdefault(key, value)

APP_DIRECTORY = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if APP_DIRECTORY not in sys.path:
    sys.path.insert(0, APP_DIRECTORY)
