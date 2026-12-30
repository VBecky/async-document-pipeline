from rest_framework.views import exception_handler


def api_exception_handler(exc, context):
    response = exception_handler(exc, context)
    if response is None:
        return None
    request = context.get("request")
    detail = response.data
    code = getattr(exc, "default_code", "error")
    if isinstance(detail, dict) and "detail" in detail and len(detail) == 1:
        message, details = str(detail["detail"]), {}
    else:
        message, details = "Validation failed." if response.status_code == 400 else "Error.", detail
    response.data = {
        "error": {"code": code, "message": message, "details": details},
        "request_id": getattr(request, "request_id", None),
    }
    return response
