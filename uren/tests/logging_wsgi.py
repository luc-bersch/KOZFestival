"""Alleen voor de subprocessproef: forceer Gunicorns eigen 500-fallback."""
from feestbouwers.wsgi import application as django_application


def application(environ, start_response):
    if environ.get("PATH_INFO", "").startswith("/worker-failure/"):
        raise RuntimeError(environ["PATH_INFO"])
    return django_application(environ, start_response)
