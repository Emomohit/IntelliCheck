from django.urls import path
from . import views

urlpatterns = [
    path('', views.home, name='home'),
    path('check/', views.plagiarism_check, name='plagiarism_check'),
    path('download-report/', views.download_report, name='download_report'),
    path('history/', views.comparison_history, name='comparison_history'),
    path('internet-check/', views.internet_plagiarism_check, name='internet_plagiarism_check'),
    path('internet-history/', views.internet_check_history, name='internet_check_history'),
    path('internet-report/<int:pk>/', views.internet_report, name='internet_report'),
    path('internet-report/download/', views.internet_report_download, name='internet_report_download'),
]
