from django.urls import path

from . import views

urlpatterns = [
    path("auth/register/", views.RegisterView.as_view(), name="register"),
    path("auth/login/", views.LoginView.as_view(), name="login"),
    path("auth/refresh/", views.RefreshView.as_view(), name="refresh"),
    path("auth/me/", views.MeView.as_view(), name="me"),
    path("documents/upload-intent/", views.UploadIntentView.as_view(), name="upload-intent"),
    path("documents/upload/<str:token>/", views.SignedUploadView.as_view(), name="signed-upload"),
    path("documents/download/<str:token>/", views.SignedDownloadView.as_view(),
         name="signed-download"),
    path("documents/search/", views.DocumentSearchView.as_view(), name="document-search"),
    path("documents/stats/", views.StatsView.as_view(), name="document-stats"),
    path("documents/", views.DocumentListView.as_view(), name="document-list"),
    path("documents/<uuid:pk>/", views.DocumentDetailView.as_view(), name="document-detail"),
    path("documents/<uuid:pk>/complete/", views.CompleteUploadView.as_view(),
         name="document-complete"),
    path("documents/<uuid:pk>/retry/", views.RetryDocumentView.as_view(), name="document-retry"),
    path("documents/<uuid:pk>/history/", views.DocumentHistoryView.as_view(),
         name="document-history"),
    path("documents/<uuid:pk>/jobs/", views.DocumentJobsView.as_view(), name="document-jobs"),
    path("documents/<uuid:pk>/download-url/", views.DownloadUrlView.as_view(),
         name="document-download-url"),
]
