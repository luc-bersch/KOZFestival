"""Log route-identiteiten, nooit URL's, query's of bezoekersheaders."""
import logging
import re

from gunicorn.glogging import Logger


def route_name(path):
    from django.urls import Resolver404, resolve

    try:
        name = resolve(path).view_name
    except (Resolver404, ValueError):
        return "unmatched"
    return name if name and re.fullmatch(r"[\w:.-]+", name) else "unnamed"


def safe_method(method):
    return method if method in {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"} else "OTHER"


class RequestLogFilter(logging.Filter):
    """Django-foutmeldingen bevatten anders het pad en soms de volledige URL."""

    def filter(self, record):
        request = getattr(record, "request", None)
        if request is not None:
            exception = record.exc_info[0].__name__ if record.exc_info else "none"
            record.msg = "method=%s route=%s status=%s exception=%s"
            # De ontwikkelserver (runserver) geeft hier de socket mee, geen request.
            record.args = (safe_method(getattr(request, "method", None)), route_name(getattr(request, "path_info", "")),
                getattr(record, "status_code", "unknown"), exception)
            # Traceback/exceptiontekst kan de ongeredigeerde URL bevatten.
            record.exc_info = None
            record.exc_text = None
            record.stack_info = None
        return True


class RouteLogger(Logger):
    def access(self, resp, req, environ, request_time):
        if self.cfg.accesslog:
            status = str(resp.status).split()[0]
            self.access_log.info("method=%s route=%s status=%s duration=%.6f",
                safe_method(environ.get("REQUEST_METHOD")),
                route_name(environ.get("PATH_INFO", "")),
                status, request_time.total_seconds())

    def error(self, msg, *args, **kwargs):
        if str(msg).startswith("Error handling request"):
            return super().error("Request handling failed; request details redacted")
        return super().error(msg, *args, **kwargs)

    def warning(self, msg, *args, **kwargs):
        if str(msg).startswith("Invalid request"):
            return super().warning("Invalid HTTP request; request details redacted")
        return super().warning(msg, *args, **kwargs)

    def exception(self, msg, *args, **kwargs):
        if str(msg).startswith("Error handling request"):
            return super().error("Request handling failed; request details redacted")
        return super().exception(msg, *args, **kwargs)
