from django.urls import path
from . import views, feature_views

urlpatterns = [
    path('', views.home, name='home'),
    path('check/', views.plagiarism_check, name='plagiarism_check'),
    path('download-report/', views.download_report, name='download_report'),
    path('history/', views.comparison_history, name='comparison_history'),
    path('internet-check/', views.internet_plagiarism_check, name='internet_plagiarism_check'),
    path('internet-history/', views.internet_check_history, name='internet_check_history'),
    path('internet-report/<int:pk>/', views.internet_report, name='internet_report'),
    path('internet-report/download/', views.internet_report_download, name='internet_report_download'),
    path('originality-improver/', views.originality_improver, name='originality_improver'),
    path('ai-detection/', views.ai_detection, name='ai_detection'),
    path('citation-verification/', views.citation_verification, name='citation_verification'),
    path('dashboard/', feature_views.dashboard, name='dashboard'),
    path('evolution/', feature_views.evolution_tracker, name='evolution_tracker'),
    path('evolution/<int:pk>/', feature_views.evolution_detail, name='evolution_detail'),
    path('recommendations/', feature_views.source_recommendation, name='source_recommendation'),
    path('passport/', feature_views.passport_issue, name='passport_issue'),
    path('passport/verify/', feature_views.passport_verify, name='passport_verify_form'),
    path('passport/verify/<str:token>/', feature_views.passport_verify, name='passport_verify'),
    path('passport/<str:passport_id>/', feature_views.passport_view, name='passport_view'),
]
