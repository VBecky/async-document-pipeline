import re

from django.conf import settings
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from .models import Document, TokenPurpose
from .search import apply_filters, search_documents
from .serializers import (
    DocumentDetailSerializer,
    DocumentSerializer,
    HistorySerializer,
    JobSerializer,
    RegisterSerializer,
    UploadIntentSerializer,
)
from .services import (
    CompletionRejected,
    IdempotencyConflict,
    InvalidTransition,
    complete_upload,
    create_upload_intent,
    delete_document,
    retry_document,
    user_stats,
)
from .storage import ObjectNotFound, get_storage
from .tokens import TokenError, issue_token, peek_token, redeem_token


def visible_documents(user):
    """Owner isolation: non-staff see only their own (others 404, not 403,
    so existence never leaks). Staff may read all, never write others'."""
    qs = Document.objects.select_related("owner", "duplicate_of")
    return qs if user.is_staff else qs.filter(owner=user)


def owned_document(user, pk):
    """Write access: owner only. Non-staff strangers get 404 (existence
    never leaks); staff, who may legitimately read it, get an honest 403."""
    document = get_object_or_404(Document, id=pk)
    if document.owner_id != user.id:
        if user.is_staff:
            raise PermissionDenied("Staff may read but not modify others' documents.")
        raise Http404("Document not found.")
    return document


@extend_schema(request=RegisterSerializer, responses={201: OpenApiTypes.OBJECT})
class RegisterView(APIView):
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth"

    def post(self, request):
        serializer = RegisterSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        return Response({"id": user.id, "username": user.username, "email": user.email},
                        status=status.HTTP_201_CREATED)


class LoginView(TokenObtainPairView):
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth"


class RefreshView(TokenRefreshView):
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth"


@extend_schema(responses={200: OpenApiTypes.OBJECT})
class MeView(APIView):
    def get(self, request):
        u = request.user
        return Response({"id": u.id, "username": u.username, "email": u.email,
                         "is_staff": u.is_staff})


@extend_schema(request=UploadIntentSerializer, responses={201: OpenApiTypes.OBJECT})
class UploadIntentView(APIView):
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "upload_intent"

    def post(self, request):
        serializer = UploadIntentSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        try:
            document, created = create_upload_intent(
                request.user, title=data["title"], filename=data["filename"],
                content_type=data["content_type"], size=data["size"], sha256=data["sha256"],
                idempotency_key=request.headers.get("Idempotency-Key", ""),
                callback_url=data["callback_url"])
        except IdempotencyConflict as exc:
            return Response({"error": {"code": "idempotency_conflict",
                                       "message": str(exc)}},
                            status=status.HTTP_409_CONFLICT)
        if document.status != "PENDING_UPLOAD":
            # Replay after completion: never hand out a fresh upload URL
            # that could overwrite a processed document's bytes.
            return Response({
                "document": DocumentSerializer(document).data, "upload": None,
                "expires_in_seconds": 0,
                "next_step": f"Document is {document.status}; no upload needed.",
            }, status=status.HTTP_200_OK)
        storage = get_storage()
        presigned = storage.presigned_upload_url(
            document.storage_key, document.declared_content_type,
            settings.UPLOAD_TOKEN_TTL_SECONDS)
        if presigned:
            upload = {"method": "PUT", "url": presigned, "headers": {
                "Content-Type": document.declared_content_type}}
        else:
            token = issue_token(document, TokenPurpose.UPLOAD, settings.UPLOAD_TOKEN_TTL_SECONDS)
            upload = {"method": "PUT",
                      "url": request.build_absolute_uri(f"/api/v1/documents/upload/{token}/"),
                      "headers": {"Content-Type": "application/octet-stream"}}
        return Response({
            "document": DocumentSerializer(document).data,
            "upload": upload,
            "expires_in_seconds": settings.UPLOAD_TOKEN_TTL_SECONDS,
            "next_step": f"PUT the raw file bytes to upload.url, then POST "
                         f"/api/v1/documents/{document.id}/complete/",
        }, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)


@extend_schema(request=OpenApiTypes.BINARY, responses={200: OpenApiTypes.OBJECT})
class SignedUploadView(APIView):
    """Local-storage presigned equivalent: no JWT, the signed single-use
    token is the credential. Raw body only, streamed to storage with the
    declared size as a hard cap. Rejected requests do not burn the token."""

    permission_classes = [AllowAny]
    authentication_classes = []
    parser_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "signed_transfer"

    def put(self, request, token):
        try:
            record = peek_token(token, TokenPurpose.UPLOAD)
        except TokenError as exc:
            return Response({"error": {"code": exc.code, "message": str(exc)}},
                            status=status.HTTP_403_FORBIDDEN)
        document = record.document
        if document.status != "PENDING_UPLOAD":
            return Response({"error": {"code": "invalid_state",
                                       "message": f"Document is {document.status}."}},
                            status=status.HTTP_409_CONFLICT)
        declared = document.declared_size
        content_length = request.headers.get("Content-Length")
        if content_length and content_length.isdigit() and int(content_length) > declared:
            return Response({"error": {"code": "too_large",
                                       "message": "Upload exceeds declared size."}},
                            status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE)
        try:
            record = redeem_token(token, TokenPurpose.UPLOAD)
        except TokenError as exc:
            return Response({"error": {"code": exc.code, "message": str(exc)}},
                            status=status.HTTP_403_FORBIDDEN)

        def chunks():
            while True:
                chunk = request.read(64 * 1024)
                if not chunk:
                    break
                yield chunk

        try:
            stored = get_storage().put_stream(document.storage_key, chunks(), declared)
        except ValueError:
            return Response({"error": {"code": "too_large",
                                       "message": "Upload exceeds declared size."}},
                            status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE)
        return Response({"document_id": str(document.id), "stored_bytes": stored,
                         "next_step": f"POST /api/v1/documents/{document.id}/complete/"})


@extend_schema(request=None, responses={202: DocumentSerializer})
class CompleteUploadView(APIView):
    def post(self, request, pk):
        document = owned_document(request.user, pk)
        try:
            document = complete_upload(document, actor=str(request.user.id))
        except CompletionRejected as exc:
            return Response({"error": {"code": exc.code, "message": str(exc)}},
                            status=status.HTTP_422_UNPROCESSABLE_ENTITY)
        code = (status.HTTP_200_OK if document.status == "READY"
                else status.HTTP_202_ACCEPTED)
        if document.status == "FAILED":
            code = status.HTTP_422_UNPROCESSABLE_ENTITY
        return Response(DocumentSerializer(document).data, status=code)


@extend_schema(responses={200: DocumentSerializer(many=True)})
class DocumentListView(APIView):
    @extend_schema(operation_id="documents_list")
    def get(self, request):
        qs = apply_filters(visible_documents(request.user), request.query_params)
        page = self.paginate(request, qs)
        return page

    def paginate(self, request, qs):
        from apps.common.pagination import StandardPagination

        paginator = StandardPagination()
        items = paginator.paginate_queryset(qs, request, view=self)
        return paginator.get_paginated_response(DocumentSerializer(items, many=True).data)


@extend_schema(responses={200: DocumentDetailSerializer})
class DocumentDetailView(APIView):
    @extend_schema(operation_id="documents_retrieve")
    def get(self, request, pk):
        document = get_object_or_404(visible_documents(request.user), id=pk)
        return Response(DocumentDetailSerializer(document).data)

    @extend_schema(operation_id="documents_delete", responses={204: None})
    def delete(self, request, pk):
        document = owned_document(request.user, pk)
        delete_document(document)
        return Response(status=status.HTTP_204_NO_CONTENT)


@extend_schema(responses={200: DocumentSerializer(many=True)})
class DocumentSearchView(APIView):
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "search"

    @extend_schema(operation_id="documents_search")
    def get(self, request):
        qs = apply_filters(visible_documents(request.user), request.query_params)
        qs, ranked = search_documents(qs, request.query_params.get("q", ""))
        from apps.common.pagination import StandardPagination

        paginator = StandardPagination()
        items = paginator.paginate_queryset(qs, request, view=self)
        response = paginator.get_paginated_response(DocumentSerializer(items, many=True).data)
        response.data["search"] = {"query": request.query_params.get("q", ""),
                                   "engine": "postgresql_fts_ranked" if ranked
                                   else "token_fallback"}
        return response


@extend_schema(responses={200: HistorySerializer(many=True)})
class DocumentHistoryView(APIView):
    def get(self, request, pk):
        document = get_object_or_404(visible_documents(request.user), id=pk)
        return Response(HistorySerializer(document.history.all(), many=True).data)


@extend_schema(responses={200: JobSerializer(many=True)})
class DocumentJobsView(APIView):
    def get(self, request, pk):
        document = get_object_or_404(visible_documents(request.user), id=pk)
        return Response(JobSerializer(document.jobs.all(), many=True).data)


@extend_schema(request=None, responses={202: DocumentSerializer})
class RetryDocumentView(APIView):
    def post(self, request, pk):
        document = owned_document(request.user, pk)
        try:
            document = retry_document(document, actor=str(request.user.id))
        except InvalidTransition as exc:
            return Response({"error": {"code": "invalid_transition", "message": str(exc)}},
                            status=status.HTTP_409_CONFLICT)
        except CompletionRejected as exc:
            return Response({"error": {"code": exc.code, "message": str(exc)}},
                            status=status.HTTP_409_CONFLICT)
        return Response(DocumentSerializer(document).data, status=status.HTTP_202_ACCEPTED)


@extend_schema(responses={200: OpenApiTypes.OBJECT})
class DownloadUrlView(APIView):
    def get(self, request, pk):
        document = get_object_or_404(visible_documents(request.user), id=pk)
        if document.status != "READY":
            return Response({"error": {"code": "not_ready",
                                       "message": f"Document is {document.status}."}},
                            status=status.HTTP_409_CONFLICT)
        presigned = get_storage().presigned_download_url(
            document.storage_key, settings.DOWNLOAD_TOKEN_TTL_SECONDS)
        if presigned:
            url = presigned
        else:
            token = issue_token(document, TokenPurpose.DOWNLOAD,
                                settings.DOWNLOAD_TOKEN_TTL_SECONDS)
            url = request.build_absolute_uri(f"/api/v1/documents/download/{token}/")
        return Response({"download_url": url,
                         "expires_in_seconds": settings.DOWNLOAD_TOKEN_TTL_SECONDS})


@extend_schema(responses={200: OpenApiTypes.BINARY})
class SignedDownloadView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "signed_transfer"

    def get(self, request, token):
        try:
            record = peek_token(token, TokenPurpose.DOWNLOAD)
        except TokenError as exc:
            return Response({"error": {"code": exc.code, "message": str(exc)}},
                            status=status.HTTP_403_FORBIDDEN)
        document = record.document
        if document.status != "READY":
            return Response({"error": {"code": "not_ready",
                                       "message": f"Document is {document.status}."}},
                            status=status.HTTP_409_CONFLICT)
        try:
            redeem_token(token, TokenPurpose.DOWNLOAD)
            stream = get_storage().open_stream(document.storage_key)
        except TokenError as exc:
            return Response({"error": {"code": exc.code, "message": str(exc)}},
                            status=status.HTTP_403_FORBIDDEN)
        except ObjectNotFound:
            return HttpResponse(status=status.HTTP_410_GONE)
        # Filename is user-controlled: strip anything that could break the
        # header (quotes, CRLF, path separators, non-ASCII).
        safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", document.original_filename)[:100] or "download"
        response = FileResponse(
            stream, content_type=document.detected_content_type
            or "application/octet-stream")
        response["Content-Disposition"] = f'attachment; filename="{safe_name}"'
        response["X-Content-Type-Options"] = "nosniff"
        return response


@extend_schema(responses={200: OpenApiTypes.OBJECT})
class StatsView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(user_stats(request.user))
