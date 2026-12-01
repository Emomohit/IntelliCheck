from django.contrib import admin
from .models import ComparisonHistory, InternetCheckHistory


@admin.register(ComparisonHistory)
class ComparisonHistoryAdmin(admin.ModelAdmin):
    list_display = ('document1_name', 'document2_name', 'similarity_percentage', 'total_matches', 'created_at')


@admin.register(InternetCheckHistory)
class InternetCheckHistoryAdmin(admin.ModelAdmin):
    list_display = ('document_name', 'estimated_percentage', 'matched_words', 'total_words', 'matching_sources_count', 'created_at')
