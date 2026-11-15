from rest_framework import serializers

from .models import Filing, FilingAlert, TrackedFiler
from .services.sec import pad_cik


class TrackedFilerSerializer(serializers.ModelSerializer):
    class Meta:
        model = TrackedFiler
        fields = ["id", "cik", "name", "added_at"]
        read_only_fields = ["id", "added_at"]
        # Duplicates are checked in validate(), against this user's list.
        validators = []

    def validate_cik(self, value):
        try:
            return pad_cik(value)
        except ValueError:
            raise serializers.ValidationError("Enter a numeric SEC CIK.")

    def validate(self, attrs):
        owner = self.context["request"].user
        if TrackedFiler.objects.filter(owner=owner, cik=attrs["cik"]).exists():
            raise serializers.ValidationError({"cik": "You already track this filer."})
        return attrs


class FilingSerializer(serializers.ModelSerializer):
    class Meta:
        model = Filing
        fields = [
            "id",
            "accession_no",
            "form",
            "filed_on",
            "filer_name",
            "issuer_name",
            "issuer_ticker",
            "url",
            "facts",
            "parsed_at",
            "detected_at",
        ]


class FilingAlertSerializer(serializers.ModelSerializer):
    filing = FilingSerializer(read_only=True)

    class Meta:
        model = FilingAlert
        fields = ["id", "filing", "created_at", "read_at"]
