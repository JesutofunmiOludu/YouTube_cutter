from django.urls import path
from .views import (
    UserVideoListCreateView,
    UserVideoDetailView,
    VideoCutListCreateView,
    VideoCutDetailView,
    TranscriptionView,
    VideoSearchView,
    SuggestCutsView,
    SuggestCutLabelsView,
    VideoCutProcessView,
    VideoCutStatusView,
    VideoCutFileDownloadView,
    VideoRecommendationsView,
    VideoKnowledgeFormatView,
    SegmentChatView,
    UserVideoShareView,
    PublicCanvasDetailView,
    PublicCanvasFormatView,
    VideoExportBundleView,
    VideoExportBundleStatusView,
    VideoExportBundleDownloadView,
    VideoHighlightDownloadView,
)

urlpatterns = [
    # Video search
    path('search/',                                      VideoSearchView.as_view(),              name='video-search'),

    # Public Read-Only Canvas Access
    path('public/canvas/<uuid:share_token>/',            PublicCanvasDetailView.as_view(),       name='public-canvas-detail'),
    path('public/canvas/<uuid:share_token>/formats/<str:format_type>/', PublicCanvasFormatView.as_view(), name='public-canvas-format'),

    # UserVideo CRUD
    path('',                                             UserVideoListCreateView.as_view(),       name='uservideo-list'),
    path('<str:pk>/',                                    UserVideoDetailView.as_view(),           name='uservideo-detail'),

    # Canvas Public Sharing Toggle (owner only)
    path('<uuid:video_pk>/share/',                       UserVideoShareView.as_view(),            name='uservideo-share'),

    # Cuts (nested under a user video)
    path('<uuid:video_pk>/cuts/',                        VideoCutListCreateView.as_view(),        name='videocut-list'),
    path('<uuid:video_pk>/cuts/<uuid:cut_pk>/',          VideoCutDetailView.as_view(),            name='videocut-detail'),

    # AI cut suggestions
    path('<uuid:video_pk>/suggest-cuts/',                SuggestCutsView.as_view(),               name='videocut-suggest'),
    path('<uuid:video_pk>/cuts/<uuid:cut_pk>/suggest-labels/', SuggestCutLabelsView.as_view(),   name='videocut-suggest-labels'),

    # Real video cutting
    path('<uuid:video_pk>/cuts/<uuid:cut_pk>/process/', VideoCutProcessView.as_view(),            name='videocut-process'),
    path('<uuid:video_pk>/cuts/<uuid:cut_pk>/status/',  VideoCutStatusView.as_view(),             name='videocut-status'),

    # Force-download the cut clip (.mp4) — bypasses cross-origin download restriction
    path('<uuid:video_pk>/cuts/<uuid:cut_pk>/file/',    VideoCutFileDownloadView.as_view(),       name='videocut-file'),

    # Export Bundle & Stitched Highlight Reel
    path('<uuid:video_pk>/export/bundle/',               VideoExportBundleView.as_view(),          name='video-export-bundle'),
    path('<uuid:video_pk>/export/bundle/status/',        VideoExportBundleStatusView.as_view(),    name='video-export-bundle-status'),
    path('<uuid:video_pk>/export/bundle/download/',      VideoExportBundleDownloadView.as_view(),  name='video-export-bundle-download'),
    path('<uuid:video_pk>/export/highlight/',            VideoHighlightDownloadView.as_view(),      name='video-export-highlight'),

    # Recommendations (AI underground discovery)
    path('<uuid:video_pk>/recommendations/',             VideoRecommendationsView.as_view(),      name='uservideo-recommendations'),

    # Multimodal Knowledge Canvas Formats & Segment Chat
    path('<uuid:video_pk>/formats/<str:format_type>/',   VideoKnowledgeFormatView.as_view(),      name='video-format-detail'),
    path('<uuid:video_pk>/segment-chat/',                SegmentChatView.as_view(),               name='video-segment-chat'),

    # Transcription
    path('<uuid:video_pk>/transcription/',               TranscriptionView.as_view(),             name='transcription-detail'),
]
