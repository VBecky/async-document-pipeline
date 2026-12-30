import logging
import re
import uuid

logger = logging.getLogger("docpipe.request")


class RequestIdMiddleware:
    """Attach/propagate X-Request-ID and log one line per request."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        candidate = request.headers.get("X-Request-ID", "")
        request.request_id = (candidate if re.fullmatch(r"[A-Za-z0-9._-]{1,64}", candidate)
                              else uuid.uuid4().hex)
        response = self.get_response(request)
        response["X-Request-ID"] = request.request_id
        logger.info("request_id=%s method=%s path=%s status=%s",
                    request.request_id, request.method, request.path, response.status_code)
        return response
