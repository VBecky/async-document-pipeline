from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from rest_framework import serializers

from .models import Document, ProcessingJob, StatusHistory

User = get_user_model()


class RegisterSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True)

    class Meta:
        model = User
        fields = ["id", "username", "email", "password"]

    def validate_email(self, value):
        if User.objects.filter(email__iexact=value).exists():
            raise serializers.ValidationError("A user with this email already exists.")
        return value

    def validate_password(self, value):
        validate_password(value)
        return value

    def create(self, validated):
        return User.objects.create_user(**validated)


class UploadIntentSerializer(serializers.Serializer):
    title = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    filename = serializers.CharField(max_length=255)
    content_type = serializers.CharField(max_length=100)
    size = serializers.IntegerField()
    sha256 = serializers.CharField(max_length=64)
    callback_url = serializers.URLField(required=False, allow_blank=True, default="")


class DocumentSerializer(serializers.ModelSerializer):
    owner = serializers.IntegerField(source="owner_id", read_only=True)
    duplicate_of = serializers.UUIDField(read_only=True, allow_null=True)

    class Meta:
        model = Document
        fields = ["id", "owner", "title", "original_filename", "declared_content_type",
                  "declared_size", "declared_sha256", "status", "actual_size",
                  "actual_sha256", "detected_content_type", "metadata", "word_count",
                  "failure_reason", "retry_count", "duplicate_of", "created_at",
                  "updated_at", "ready_at"]
        read_only_fields = fields


class DocumentDetailSerializer(DocumentSerializer):
    extracted_text = serializers.CharField(read_only=True)

    class Meta(DocumentSerializer.Meta):
        fields = DocumentSerializer.Meta.fields + ["extracted_text"]


class HistorySerializer(serializers.ModelSerializer):
    class Meta:
        model = StatusHistory
        fields = ["from_status", "to_status", "reason", "actor", "created_at"]


class JobSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProcessingJob
        fields = ["id", "status", "attempts", "last_error", "available_at", "created_at"]
