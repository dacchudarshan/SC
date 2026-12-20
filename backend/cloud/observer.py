import logging

from django.conf import settings
from django.db import DatabaseError, connections


logger = logging.getLogger(__name__)


def observe_cloud_database() -> dict[str, str]:
    alias = settings.CLOUD_DATABASE_ALIAS
    if not alias or alias not in settings.DATABASES:
        return {
            "status": "NOT_CONFIGURED",
            "database": "not configured",
        }

    try:
        with connections[alias].cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except DatabaseError:
        logger.exception("Cloud observer database probe failed for alias %s.", alias)
        return {
            "status": "UNAVAILABLE",
            "database": "unavailable",
        }
    return {
        "status": "HEALTHY",
        "database": "available",
    }
