import logging

from django.db import DatabaseError, connection
from django.http import HttpRequest, JsonResponse
from django.views.decorators.http import require_GET

logger = logging.getLogger(__name__)


@require_GET
def healthz_view(request: HttpRequest) -> JsonResponse:
    """Lightweight liveness/readiness endpoint verifying database connectivity."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except (DatabaseError, OSError):
        logger.warning("Healthcheck database connectivity check failed.", exc_info=True)
        return JsonResponse({"status": "error"}, status=503)

    return JsonResponse({"status": "ok"}, status=200)
