"""Full-text search.

PostgreSQL: weighted SearchVector + SearchRank against the GIN index
(title A > filename B > extracted text C) — real relevance ranking.
SQLite (local/tests): tokenised icontains fallback with a simple
match-count score. Same API contract; ranking quality differs and the
docs say so plainly.
"""
from django.db import connection
from django.db.models import Case, IntegerField, Q, Value, When

from .extraction import tokenize
from .models import DocumentStatus


def search_documents(queryset, query):
    tokens = tokenize((query or "")[:500])[:20]
    if not tokens:
        return queryset.order_by("-created_at"), False
    if connection.vendor == "postgresql":
        from django.contrib.postgres.search import SearchQuery, SearchRank

        search_query = SearchQuery(" ".join(tokens), config="english", search_type="websearch")
        return (queryset.filter(search_vector=search_query)
                .annotate(rank=SearchRank("search_vector", search_query))
                .order_by("-rank", "-created_at")), True
    condition = Q()
    score = Value(0, output_field=IntegerField())
    for token in tokens:
        condition |= (Q(title__icontains=token) | Q(original_filename__icontains=token)
                      | Q(extracted_text__icontains=token))
        score = score + Case(When(title__icontains=token, then=Value(3)),
                             When(extracted_text__icontains=token, then=Value(1)),
                             default=Value(0), output_field=IntegerField())
    return queryset.filter(condition).annotate(score=score).order_by("-score", "-created_at"), False


def apply_filters(queryset, params):
    status = params.get("status")
    if status:
        if status not in DocumentStatus.values:
            from rest_framework.exceptions import ValidationError

            raise ValidationError({"status": f"Must be one of {DocumentStatus.values}."})
        queryset = queryset.filter(status=status)
    if params.get("content_type"):
        allowed = {"application/pdf", "text/plain", "text/markdown",
                   "image/png", "image/jpeg"}
        if params["content_type"] not in allowed:
            from rest_framework.exceptions import ValidationError
            raise ValidationError({"content_type": f"Must be one of {sorted(allowed)}."})
        queryset = queryset.filter(declared_content_type=params["content_type"])
    from django.utils.dateparse import parse_datetime
    for param, lookup in (("created_after", "created_at__gte"),
                          ("created_before", "created_at__lte")):
        if params.get(param):
            parsed = parse_datetime(params[param])
            if parsed is None:
                from rest_framework.exceptions import ValidationError
                raise ValidationError({param: "Must be an ISO-8601 datetime."})
            queryset = queryset.filter(**{lookup: parsed})
    ordering = params.get("ordering")
    if ordering in {"created_at", "-created_at", "title", "-title", "word_count", "-word_count"}:
        queryset = queryset.order_by(ordering)
    return queryset
