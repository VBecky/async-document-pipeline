from django.db import connection
from django.http import JsonResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework.permissions import AllowAny
from rest_framework.views import APIView


@extend_schema(responses={200: OpenApiTypes.OBJECT})
class LivenessView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request):
        return JsonResponse({"status": "ok"})


@extend_schema(responses={200: OpenApiTypes.OBJECT})
class ReadinessView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request):
        checks = {}
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
            checks["database"] = "ok"
        except Exception as exc:  # noqa: BLE001 - readiness must report, not raise
            checks["database"] = f"error: {exc.__class__.__name__}"
        from apps.documents.storage import get_storage

        try:
            checks["storage"] = "ok" if get_storage().healthcheck() else "error"
        except Exception as exc:  # noqa: BLE001
            checks["storage"] = f"error: {exc.__class__.__name__}"
        ok = all(v == "ok" for v in checks.values())
        return JsonResponse({"status": "ready" if ok else "not_ready", "checks": checks},
                            status=200 if ok else 503)
