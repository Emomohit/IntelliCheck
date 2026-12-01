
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

