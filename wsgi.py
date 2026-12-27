"""Production WSGI entry point:  gunicorn 'wsgi:app'  (see docs/DEPLOYMENT.md)."""
from leadfinder import create_app

app = create_app()
