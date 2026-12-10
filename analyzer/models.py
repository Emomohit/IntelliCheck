
from django.db import models


class ComparisonHistory(models.Model):
    document1_name = models.CharField(max_length=255)
    document2_name = models.CharField(max_length=255)

    similarity_percentage = models.FloatField()

    total_matches = models.IntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return (
            f"{self.document1_name} vs "
            f"{self.document2_name}"
        )

    class Meta:
        ordering = ['-created_at']


class InternetCheckHistory(models.Model):
    """Result of one internet source-based plagiarism check."""

    document_name = models.CharField(max_length=255)

    # Percentages are estimates based only on the sources that were found
    # and could be fetched; they are not a complete scan of the internet.
    estimated_percentage = models.FloatField(default=0)
    exact_percentage = models.FloatField(default=0)
    paraphrased_percentage = models.FloatField(default=0)

    total_words = models.IntegerField(default=0)
    matched_words = models.IntegerField(default=0)
    paraphrased_words = models.IntegerField(default=0)

    sources_checked = models.IntegerField(default=0)
    matching_sources_count = models.IntegerField(default=0)

    # Lists of dicts: sources (title, url, domain, ...) and matches
    # (document excerpt, source excerpt, url, classification, confidence, ...)
    sources = models.JSONField(default=list, blank=True)
    matches = models.JSONField(default=list, blank=True)
    details = models.JSONField(default=dict, blank=True)

    model_name = models.CharField(max_length=100, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.document_name} ({self.estimated_percentage}%)"

    class Meta:
        ordering = ['-created_at']



class VersionComparison(models.Model):
    """Document Evolution Tracker result."""

    old_name = models.CharField(max_length=255)
    new_name = models.CharField(max_length=255)
    similarity = models.FloatField(default=0)
    added = models.IntegerField(default=0)
    removed = models.IntegerField(default=0)
    modified = models.IntegerField(default=0)
    unchanged = models.IntegerField(default=0)
    old_words = models.IntegerField(default=0)
    new_words = models.IntegerField(default=0)
    changes = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.old_name} -> {self.new_name}"

    class Meta:
        ordering = ['-created_at']


class RecommendationHistory(models.Model):
    """Smart Academic Source Recommendation result."""

    source_name = models.CharField(max_length=255)
    keywords = models.JSONField(default=list, blank=True)
    papers = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.source_name

    class Meta:
        ordering = ['-created_at']


class IntegrityPassport(models.Model):
    """Digital Document Integrity Passport."""

    passport_id = models.CharField(max_length=32, unique=True)
    filename = models.CharField(max_length=255)
    sha256 = models.CharField(max_length=64, db_index=True)
    size_bytes = models.BigIntegerField(default=0)
    token = models.TextField()
    issued_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.passport_id

    class Meta:
        ordering = ['-issued_at']
