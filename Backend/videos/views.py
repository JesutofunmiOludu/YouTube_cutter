from django.conf import settings
from django.core.exceptions import PermissionDenied
from rest_framework import generics, permissions, status, filters
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView
import requests

from .models import UserVideo, VideoCut, Transcription, VideoKnowledgeFormat, Video, TranscriptSegment
from .serializers import (
    UserVideoSerializer,
    UserVideoDetailSerializer,
    VideoCutSerializer,
    TranscriptionSerializer,
)
from billing.services import UsageService


# ── GET/POST /api/videos/ ──────────────────────────────────
class UserVideoListCreateView(generics.ListCreateAPIView):
    """List the authenticated user's saved videos or save a new one."""
    permission_classes = [permissions.IsAuthenticated]
    filter_backends    = [filters.SearchFilter, filters.OrderingFilter]
    search_fields      = ['video__title', 'video__channel_name']
    ordering_fields    = ['saved_at', 'last_accessed_at']
    ordering           = ['-saved_at']

    def get_queryset(self):
        return (
            UserVideo.objects
            .filter(user=self.request.user)
            .select_related('video')
            .prefetch_related('cuts')
        )

    def get_serializer_class(self):
        return UserVideoSerializer

    def perform_create(self, serializer):
        serializer.save()   # user is resolved inside serializer.create()


# ── GET/PATCH/DELETE /api/videos/<id>/ ────────────────────
class UserVideoDetailView(generics.RetrieveUpdateDestroyAPIView):
    """Retrieve, update storage type, or delete a saved video."""
    permission_classes = [permissions.IsAuthenticated]
    serializer_class   = UserVideoDetailSerializer

    def get_queryset(self):
        return (
            UserVideo.objects
            .filter(user=self.request.user)
            .select_related('video')
            .prefetch_related('cuts', 'transcription__segments')
        )

    def get_object(self):
        pk = self.kwargs.get('pk')
        user = self.request.user

        # 1. Direct match for authenticated user (if UUID)
        uv = None
        try:
            import uuid
            pk_uuid = uuid.UUID(str(pk))
            uv = (
                UserVideo.objects
                .filter(pk=pk_uuid, user=user)
                .select_related('video')
                .prefetch_related('cuts', 'transcription__segments')
                .first()
            )
        except (ValueError, TypeError, AttributeError):
            pass

        if uv:
            return uv

        # 2. Check if pk is a UserVideo belonging to another user (e.g. multi-account switch after restart)
        other_uv = None
        try:
            import uuid
            pk_uuid = uuid.UUID(str(pk))
            other_uv = (
                UserVideo.objects
                .filter(pk=pk_uuid)
                .select_related('video')
                .prefetch_related('cuts', 'transcription__segments', 'knowledge_formats')
                .first()
            )
        except (ValueError, TypeError, AttributeError):
            pass

        # 3. Check if pk is a shared Video UUID or YouTube ID
        target_video = None
        if other_uv:
            target_video = other_uv.video
        else:
            try:
                import uuid
                pk_uuid = uuid.UUID(str(pk))
                target_video = Video.objects.filter(pk=pk_uuid).first()
            except (ValueError, TypeError, AttributeError):
                pass
            if not target_video:
                target_video = Video.objects.filter(youtube_id=str(pk)).first()

        if target_video:
            # Check if current user already has a UserVideo for this video
            existing_uv = (
                UserVideo.objects
                .filter(user=user, video=target_video)
                .select_related('video')
                .prefetch_related('cuts', 'transcription__segments')
                .first()
            )
            if existing_uv:
                return existing_uv

            # If not, adopt/create a UserVideo for current user with existing cuts & transcript
            new_uv = UserVideo.objects.create(
                user=user,
                video=target_video,
                storage_type=other_uv.storage_type if other_uv else UserVideo.StorageType.REFERENCE,
                processing_status=other_uv.processing_status if other_uv else UserVideo.ProcessingStatus.COMPLETED,
                processing_stage=other_uv.processing_stage if other_uv else UserVideo.ProcessingStage.CUTS,
                preferred_format=other_uv.preferred_format if other_uv else "standard",
            )

            # Copy cuts
            if other_uv:
                for c in other_uv.cuts.all():
                    VideoCut.objects.create(
                        user_video=new_uv,
                        cut_order=c.cut_order,
                        start_seconds=c.start_seconds,
                        end_seconds=c.end_seconds,
                        title=c.title,
                        ai_suggested=c.ai_suggested,
                        ai_rationale=c.ai_rationale,
                        user_approved=c.user_approved,
                        duration_seconds=c.duration_seconds,
                    )

                # Copy knowledge formats
                for kf in other_uv.knowledge_formats.all():
                    VideoKnowledgeFormat.objects.create(
                        user_video=new_uv,
                        format_type=kf.format_type,
                        central_theme=kf.central_theme,
                        data=kf.data,
                    )

            # Copy transcription if available
            src_t = None
            if other_uv and hasattr(other_uv, 'transcriptions'):
                src_t = other_uv.transcriptions.first()
            elif hasattr(target_video, 'user_videos'):
                for uv_cand in target_video.user_videos.all():
                    if hasattr(uv_cand, 'transcriptions') and uv_cand.transcriptions.exists():
                        src_t = uv_cand.transcriptions.first()
                        break

            if src_t:
                new_t = Transcription.objects.create(
                    user_video=new_uv,
                    full_text=src_t.full_text,
                    status=src_t.status,
                    completed_at=src_t.completed_at,
                )
                for seg in src_t.segments.all():
                    TranscriptSegment.objects.create(
                        transcription=new_t,
                        segment_order=seg.segment_order,
                        start_seconds=seg.start_seconds,
                        end_seconds=seg.end_seconds,
                        text=seg.text,
                        confidence_score=seg.confidence_score,
                    )

            return (
                UserVideo.objects
                .filter(pk=new_uv.pk)
                .select_related('video')
                .prefetch_related('cuts', 'transcription__segments')
                .first()
            )

        from django.http import Http404
        raise Http404("Video not found.")

    # Update last_accessed_at only when touch=true and heal stuck processes
    def retrieve(self, request, *args, **kwargs):
        from django.utils import timezone
        from .processing_pipeline import trigger_processing_if_needed
        instance = self.get_object()
        if request.query_params.get('touch') in ('true', '1'):
            instance.last_accessed_at = timezone.now()
            instance.save(update_fields=['last_accessed_at'])
        
        # Self-heal if the background thread died (e.g. server restart)
        trigger_processing_if_needed(instance)

        # Auto-refresh fallback cuts if a transcript is now available
        from .processing_pipeline import refresh_cuts_from_transcript_if_needed
        if refresh_cuts_from_transcript_if_needed(instance):
            instance = self.get_object()

        serializer = self.get_serializer(instance)
        return Response(serializer.data)


# ── GET/POST /api/videos/<id>/cuts/ ───────────────────────
class VideoCutListCreateView(generics.ListCreateAPIView):
    """List or create cuts for a specific user video."""
    permission_classes = [permissions.IsAuthenticated]
    serializer_class   = VideoCutSerializer

    def _get_user_video(self):
        return UserVideo.objects.get(
            pk=self.kwargs['video_pk'],
            user=self.request.user,
        )

    def get_queryset(self):
        return VideoCut.objects.filter(
            user_video__pk=self.kwargs['video_pk'],
            user_video__user=self.request.user,
        )

    def perform_create(self, serializer):
        # ── Freemium enforcement ──────────────────────────
        try:
            UsageService.check_and_increment(self.request.user, 'cut')
        except PermissionDenied as exc:
            from rest_framework.exceptions import PermissionDenied as DRFPermissionDenied
            raise DRFPermissionDenied(str(exc))

        user_video = self._get_user_video()
        # Auto-assign cut_order as next in sequence
        next_order = (
            VideoCut.objects
            .filter(user_video=user_video)
            .count() + 1
        )
        serializer.save(user_video=user_video, cut_order=next_order)


# ── GET/PATCH/DELETE /api/videos/<id>/cuts/<cut_id>/ ──────
class VideoCutDetailView(generics.RetrieveUpdateDestroyAPIView):
    """Read, update, or delete a single cut."""
    permission_classes = [permissions.IsAuthenticated]
    serializer_class   = VideoCutSerializer

    def get_queryset(self):
        return VideoCut.objects.filter(
            user_video__pk=self.kwargs['video_pk'],
            user_video__user=self.request.user,
        )

    def get_object(self):
        return self.get_queryset().get(pk=self.kwargs['cut_pk'])

    def update(self, request, *args, **kwargs):
        """
        On time-range edits, invalidate the existing processed clip.

        If start_seconds or end_seconds change and the cut already has a
        processed file (download_status == 'ready'), we:
          1. Delete the old .mp4 from disk (frees storage immediately).
          2. Reset download_status → 'pending' and download_url → None.

        The user must click "Cut" again to re-process at the new range.
        """
        import os
        from django.conf import settings as dj_settings

        cut = self.get_object()
        is_time_change = (
            'start_seconds' in request.data or
            'end_seconds'   in request.data
        )
        was_ready = cut.download_status == VideoCut.DownloadStatus.READY

        if is_time_change and was_ready:
            # ── Remove the stale clip file from disk ─────────────────────────
            if cut.download_url:
                relative  = cut.download_url.lstrip('/')           # media/cuts/<file>
                media_rel = relative[len('media/'):]               # cuts/<file>
                file_path = os.path.join(str(dj_settings.MEDIA_ROOT), media_rel)
                try:
                    os.remove(file_path)
                except OSError:
                    pass   # already gone — that's fine

            # ── Inject reset fields into the request before serializer runs ──
            # We use a mutable copy so we don't mutate the original QueryDict.
            data = request.data.copy() if hasattr(request.data, 'copy') else dict(request.data)
            data['download_status'] = 'pending'
            data['download_url']    = None
            request._full_data = data   # patch for DRF's partial update path

        return super().update(request, *args, **kwargs)

    def perform_update(self, serializer):
        """Persist download_status reset alongside time-range changes."""
        cut  = self.get_object()
        data = self.request.data
        is_time_change = (
            'start_seconds' in data or
            'end_seconds'   in data
        )
        was_ready = cut.download_status == VideoCut.DownloadStatus.READY

        if is_time_change and was_ready:
            serializer.save(download_status='pending', download_url=None)
        else:
            serializer.save()


# ── GET /api/videos/<id>/transcription/ ───────────────────
class TranscriptionView(generics.RetrieveAPIView):
    """Return the transcription (with all segments) for a user video."""
    permission_classes = [permissions.IsAuthenticated]
    serializer_class   = TranscriptionSerializer

    def get_object(self):
        return Transcription.objects.select_related('user_video').prefetch_related('segments').get(
            user_video__pk=self.kwargs['video_pk'],
            user_video__user=self.request.user,
        )


# ── POST /api/videos/<id>/suggest-cuts/ ───────────────────
class SuggestCutsView(APIView):
    """
    Trigger Gemini AI to analyse the video transcript and suggest cut points.
    Returns the newly created VideoCut objects.

    Throttled to 'cuts' scope (50/hour per user).
    Freemium: counts against the user's monthly cut allowance.
    """
    permission_classes = [permissions.IsAuthenticated]
    throttle_scope     = 'cuts'
    throttle_classes   = [ScopedRateThrottle]

    def post(self, request, video_pk):
        # ── Ownership check ───────────────────────────────
        try:
            user_video = UserVideo.objects.select_related('video').prefetch_related(
                'transcription__segments'
            ).get(pk=video_pk, user=request.user)
        except UserVideo.DoesNotExist:
            return Response(
                {'error': {'code': 'not_found', 'message': 'Video not found.'}},
                status=status.HTTP_404_NOT_FOUND,
            )

        # ── Freemium check ────────────────────────────────
        try:
            UsageService.check_and_increment(request.user, 'cut')
        except PermissionDenied as exc:
            return Response(
                {'error': {'code': 'plan_limit_reached', 'message': str(exc)}},
                status=status.HTTP_403_FORBIDDEN,
            )

        # ── Delete existing AI suggestions (keep user-created ones) ───
        VideoCut.objects.filter(
            user_video=user_video,
            ai_suggested=True,
            user_approved=False,
        ).delete()

        # ── Trigger AI cut suggestion ──────────────────────
        from .ai_service import suggest_cuts
        suggestions = suggest_cuts(user_video)

        # ── Persist suggestions ───────────────────────────
        created_cuts = []
        for i, s in enumerate(suggestions, start=1):
            cut = VideoCut.objects.create(
                user_video=user_video,
                cut_order=i,
                start_seconds=s['start_seconds'],
                end_seconds=s['end_seconds'],
                title=s.get('title', f'Segment {i}'),
                ai_rationale=s.get('rationale', ''),
                ai_suggested=True,
                user_approved=False,
            )
            created_cuts.append(cut)

        serializer = VideoCutSerializer(created_cuts, many=True)
        return Response(
            {'cuts': serializer.data, 'count': len(created_cuts)},
            status=status.HTTP_201_CREATED,
        )


# ── POST /api/videos/<video_pk>/cuts/<cut_pk>/suggest-labels/ ──
class SuggestCutLabelsView(APIView):
    """
    Ask the AI to generate a title and description for a specific cut segment,
    based on the transcript excerpt within that cut's time range.

    Always returns HTTP 200 — the 'source' field distinguishes between:
      - 'ai':       Gemini generated the label from the transcript / metadata
      - 'fallback': No API key or AI failure; positional label was used

    Returns:
        { "title": "...", "description": "...", "source": "ai"|"fallback" }
    """
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, video_pk, cut_pk):
        # Ownership check
        try:
            user_video = UserVideo.objects.select_related('video').prefetch_related(
                'transcription__segments'
            ).get(pk=video_pk, user=request.user)
        except UserVideo.DoesNotExist:
            return Response(
                {'error': {'code': 'not_found', 'message': 'Video not found.'}},
                status=status.HTTP_404_NOT_FOUND,
            )

        # Cut existence check
        try:
            cut = user_video.cuts.get(pk=cut_pk)
        except VideoCut.DoesNotExist:
            return Response(
                {'error': {'code': 'not_found', 'message': 'Cut not found.'}},
                status=status.HTTP_404_NOT_FOUND,
            )

        total_duration = user_video.video.duration_seconds or None

        from .ai_service import suggest_cut_labels
        labels = suggest_cut_labels(
            user_video,
            cut.start_seconds,
            cut.end_seconds,
            total_duration=total_duration,
        )

        # Always 200 — the 'source' field tells the client if AI was used
        return Response(labels, status=status.HTTP_200_OK)


import re

def parse_iso8601_duration(duration_str):
    if not duration_str:
        return 0
    match = re.match(r'PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?', duration_str)
    if not match:
        return 0
    hours = int(match.group(1) or 0)
    minutes = int(match.group(2) or 0)
    seconds = int(match.group(3) or 0)
    return hours * 3600 + minutes * 60 + seconds


# ── GET /api/videos/search/?q=<query> ─────────────────────
class VideoSearchView(APIView):
    """
    Search YouTube for videos.
    Returns a list of results with title, channel, thumbnail, duration, and view count.
    Falls back to an empty list when no API key is configured.

    Throttled to 'search' scope (30/hour) to protect the YouTube API quota.
    """
    permission_classes = [permissions.IsAuthenticated]
    throttle_scope     = 'search'
    throttle_classes   = [ScopedRateThrottle]

    def get(self, request):
        query    = request.query_params.get('q', '').strip()
        max_res  = min(int(request.query_params.get('limit', 25)), 50)
        order    = request.query_params.get('order', 'relevance').strip()
        duration = request.query_params.get('duration', 'any').strip()

        allowed_orders = {
            'relevance': 'relevance',
            'views': 'viewCount',
            'viewCount': 'viewCount',
            'date': 'date',
            'rating': 'rating',
            'title': 'title',
        }
        yt_order = allowed_orders.get(order, 'relevance')

        if not query:
            return Response({'results': []})

        # ── Check shared cache before hitting external YouTube API ────
        import hashlib
        from django.core.cache import cache

        cache_key_raw = f"yt_search:{query.lower()}:{duration}:{yt_order}:{max_res}"
        cache_key = f"yt_search:{hashlib.md5(cache_key_raw.encode()).hexdigest()}"
        cached_results = cache.get(cache_key)
        if cached_results is not None:
            return Response({'results': cached_results, 'cached': True})

        # ── Freemium enforcement (only for fresh upstream API requests) ────
        try:
            UsageService.check_and_increment(request.user, 'search')
        except PermissionDenied as exc:
            return Response(
                {'error': {'code': 'plan_limit_reached', 'message': str(exc)}},
                status=status.HTTP_403_FORBIDDEN,
            )

        api_key = settings.YOUTUBE_API_KEY
        if not api_key:
            return Response({'results': [], 'warning': 'YouTube API key not configured.'})

        search_params = {
            'key':        api_key,
            'q':          query,
            'part':       'snippet',
            'type':       'video',
            'order':      yt_order,
            'maxResults': max_res,
        }
        if duration in ('short', 'medium', 'long'):
            search_params['videoDuration'] = duration

        import time as _time
        max_retries = 3
        items = []
        for attempt in range(max_retries):
            try:
                resp = requests.get(
                    'https://www.googleapis.com/youtube/v3/search',
                    params=search_params,
                    timeout=10,
                )
                resp.raise_for_status()
                items = resp.json().get('items', [])
                break
            except requests.RequestException as e:
                if attempt < max_retries - 1:
                    _time.sleep(1)
                    continue
                return Response(
                    {'error': {'code': 'upstream_error', 'message': str(e)}},
                    status=status.HTTP_502_BAD_GATEWAY,
                )

        video_ids = [
            item['id']['videoId'] for item in items
            if item.get('id', {}).get('videoId')
        ]
        stats_map = {}
        if video_ids:
            try:
                stats_resp = requests.get(
                    'https://www.googleapis.com/youtube/v3/videos',
                    params={
                        'key':  api_key,
                        'id':   ','.join(video_ids),
                        'part': 'statistics,contentDetails',
                    },
                    timeout=10,
                )
                if stats_resp.status_code == 200:
                    for v_item in stats_resp.json().get('items', []):
                        v_id = v_item.get('id')
                        st = v_item.get('statistics', {})
                        cd = v_item.get('contentDetails', {})
                        raw_cnt = st.get('viewCount')
                        dur_iso = cd.get('duration', '')
                        stats_map[v_id] = {
                            'view_count': int(raw_cnt) if raw_cnt is not None else None,
                            'duration_seconds': parse_iso8601_duration(dur_iso),
                        }
            except Exception:
                pass

        import html

        results = [
            {
                'youtube_id':       item['id']['videoId'],
                'title':            html.unescape(item['snippet']['title']),
                'channel_name':     html.unescape(item['snippet']['channelTitle']),
                'thumbnail_url':    item['snippet']['thumbnails'].get('high', {}).get('url'),
                'published_at':     item['snippet'].get('publishedAt', '')[:10],
                'duration_seconds': stats_map.get(item['id']['videoId'], {}).get('duration_seconds', 0),
                'view_count':       stats_map.get(item['id']['videoId'], {}).get('view_count'),
            }
            for item in items
            if item.get('id', {}).get('videoId')
        ]

        # Cache for 3 hours (10,800 seconds)
        cache.set(cache_key, results, timeout=10800)
        return Response({'results': results, 'cached': False})


# ── GET /api/videos/<video_pk>/recommendations/ ──────────
class VideoRecommendationsView(APIView):
    """
    Returns AI-discovered related video recommendations for a given UserVideo.
    Uses pre-computed recommendations stored underground during processing.
    If none exist yet, automatically discovers and caches them.
    """
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, video_pk):
        try:
            user_video = UserVideo.objects.select_related('video').get(
                pk=video_pk,
                user=request.user,
            )
        except UserVideo.DoesNotExist:
            return Response(
                {'error': {'code': 'not_found', 'message': 'Video not found.'}},
                status=status.HTTP_404_NOT_FOUND,
            )

        from videos.recommendation_service import get_or_discover_recommendations
        limit = min(int(request.query_params.get('limit', 8)), 20)
        recs = get_or_discover_recommendations(user_video, limit=limit)
        return Response({'results': recs})


# ─────────────────────────────────────────────────────────────────────────────
# Background worker for video cutting
# ─────────────────────────────────────────────────────────────────────────────

def _run_cut_in_background(cut_id: str) -> None:
    """
    Background thread entry point.

    Downloads the full YouTube video using yt-dlp, then extracts the
    requested segment with ffmpeg (stream-copy / no re-encode).
    Updates the VideoCut row on the main DB connection when done.
    """
    import os
    import tempfile
    import django
    from django.conf import settings as dj_settings

    # Django ORM is safe to use from threads as long as we use a fresh
    # connection (Django handles this automatically per-thread).
    try:
        cut        = VideoCut.objects.select_related('user_video__video').get(pk=cut_id)
        youtube_id = cut.user_video.video.youtube_id
        start_s    = int(cut.start_seconds)
        end_s      = int(cut.end_seconds)

        # Sanitise a filename-safe title fragment
        safe_title = ''.join(
            c if c.isalnum() or c in ('-', '_') else '_'
            for c in (cut.title or f'cut_{cut.cut_order}')
        )[:40]
        output_filename = f"{cut_id}_{safe_title}.mp4"
        output_path     = str(dj_settings.CUTS_DIR / output_filename)

        # If we already produced this file, skip downloading again
        if os.path.exists(output_path) and os.path.getsize(output_path) > 0:
            relative_url = f"{dj_settings.MEDIA_URL}cuts/{output_filename}"
            cut.download_url    = relative_url
            cut.download_status = VideoCut.DownloadStatus.READY
            cut.save(update_fields=['download_url', 'download_status'])
            return

        from .utils import download_and_cut_youtube_video

        # Single step — download only the clip's time range and write directly
        # to the output file.  Much faster than downloading the whole video.
        download_and_cut_youtube_video(
            youtube_id  = youtube_id,
            start_seconds = start_s,
            end_seconds   = end_s,
            output_path   = output_path,
        )

        # Step 4 — Persist the download URL on the cut record
        relative_url = f"{dj_settings.MEDIA_URL}cuts/{output_filename}"
        cut.download_url    = relative_url
        cut.download_status = VideoCut.DownloadStatus.READY
        cut.save(update_fields=['download_url', 'download_status'])

    except Exception as exc:
        import traceback
        print(f"[video-cut] ERROR for cut {cut_id}: {exc}\n{traceback.format_exc()}")
        try:
            cut = VideoCut.objects.get(pk=cut_id)
            cut.download_status = VideoCut.DownloadStatus.FAILED
            cut.save(update_fields=['download_status'])
        except Exception:
            pass


# ── POST /api/videos/<video_pk>/cuts/<cut_pk>/process/ ───────────────────────
class VideoCutProcessView(APIView):
    """
    Start server-side video cutting for a specific cut segment.

    Immediately returns HTTP 202 Accepted and launches the actual work
    (yt-dlp download + ffmpeg copy-cut) in a background thread.

    The frontend should poll GET .../status/ every 3 s until
    download_status becomes 'ready' or 'failed'.

    Returns:
        202  { id, download_status: 'processing' }   — job started
        409  { error }                               — already processing
        404  { error }                               — cut / video not found
    """
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, video_pk, cut_pk):
        # ── Ownership check ──────────────────────────────────────────────────
        try:
            user_video = UserVideo.objects.select_related('video').get(
                pk=video_pk, user=request.user
            )
        except UserVideo.DoesNotExist:
            return Response(
                {'error': {'code': 'not_found', 'message': 'Video not found.'}},
                status=status.HTTP_404_NOT_FOUND,
            )

        try:
            cut = VideoCut.objects.get(pk=cut_pk, user_video=user_video)
        except VideoCut.DoesNotExist:
            return Response(
                {'error': {'code': 'not_found', 'message': 'Cut not found.'}},
                status=status.HTTP_404_NOT_FOUND,
            )

        # ── Idempotency guard — don't double-launch ──────────────────────────
        if cut.download_status == VideoCut.DownloadStatus.PROCESSING:
            serializer = VideoCutSerializer(cut)
            return Response(serializer.data, status=status.HTTP_409_CONFLICT)

        # ── Mark as processing immediately so the UI reacts ──────────────────
        cut.download_status = VideoCut.DownloadStatus.PROCESSING
        cut.save(update_fields=['download_status'])

        # ── Spawn background thread ──────────────────────────────────────────
        import threading
        thread = threading.Thread(
            target=_run_cut_in_background,
            args=(str(cut.id),),
            daemon=True,
            name=f"cut-{cut.id}",
        )
        thread.start()

        serializer = VideoCutSerializer(cut)
        return Response(serializer.data, status=status.HTTP_202_ACCEPTED)


# ── GET /api/videos/<video_pk>/cuts/<cut_pk>/status/ ─────────────────────────
class VideoCutStatusView(APIView):
    """
    Return the current download_status and download_url for a cut.

    Used by the frontend to poll for completion after calling /process/.

    Returns:
        200 { id, download_status, download_url }
    """
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, video_pk, cut_pk):
        try:
            user_video = UserVideo.objects.get(pk=video_pk, user=request.user)
        except UserVideo.DoesNotExist:
            return Response(
                {'error': {'code': 'not_found', 'message': 'Video not found.'}},
                status=status.HTTP_404_NOT_FOUND,
            )

        try:
            cut = VideoCut.objects.get(pk=cut_pk, user_video=user_video)
        except VideoCut.DoesNotExist:
            return Response(
                {'error': {'code': 'not_found', 'message': 'Cut not found.'}},
                status=status.HTTP_404_NOT_FOUND,
            )

        return Response({
            'id':              str(cut.id),
            'download_status': cut.download_status,
            'download_url':    cut.download_url,
        }, status=status.HTTP_200_OK)


# ── GET /api/videos/<video_pk>/cuts/<cut_pk>/file/ ────────────────────────────
class VideoCutFileDownloadView(APIView):
    """
    Stream the cut .mp4 clip to the browser as a forced download.

    The `download` attribute on HTML anchor tags is silently ignored by
    browsers when the file URL is cross-origin (e.g. Next.js on :3000
    linking to Django media on :8000).  This view re-serves the file
    through the API origin, adding a  Content-Disposition: attachment
    header so the browser always offers a Save-As dialog.

    Returns:
        200  — streams the .mp4 file
        404  — cut or file not found / not yet ready
    """
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, video_pk, cut_pk):
        import os
        import mimetypes
        from django.http import FileResponse

        # ── Ownership check ──────────────────────────────────────────────────
        try:
            user_video = UserVideo.objects.get(pk=video_pk, user=request.user)
        except UserVideo.DoesNotExist:
            return Response(
                {'error': {'code': 'not_found', 'message': 'Video not found.'}},
                status=status.HTTP_404_NOT_FOUND,
            )

        try:
            cut = VideoCut.objects.get(pk=cut_pk, user_video=user_video)
        except VideoCut.DoesNotExist:
            return Response(
                {'error': {'code': 'not_found', 'message': 'Cut not found.'}},
                status=status.HTTP_404_NOT_FOUND,
            )

        # ── Check file is ready ───────────────────────────────────────────────
        if cut.download_status != VideoCut.DownloadStatus.READY or not cut.download_url:
            return Response(
                {'error': {'code': 'not_ready', 'message': 'Clip is not ready yet.'}},
                status=status.HTTP_404_NOT_FOUND,
            )

        # download_url is a relative URL like  /media/cuts/<filename>.mp4
        # Resolve it to an absolute filesystem path
        relative   = cut.download_url.lstrip('/')          # "media/cuts/<filename>.mp4"
        media_rel  = relative[len('media/'):]              # "cuts/<filename>.mp4"
        file_path  = os.path.join(settings.MEDIA_ROOT, media_rel)

        if not os.path.exists(file_path):
            return Response(
                {'error': {'code': 'file_missing', 'message': 'Clip file not found on disk.'}},
                status=status.HTTP_404_NOT_FOUND,
            )

        # ── Derive a friendly filename for the download ───────────────────────
        safe_title = ''.join(
            c if c.isalnum() or c in (' ', '-', '_') else '_'
            for c in (cut.title or f'clip_{cut.cut_order}')
        ).strip()[:60]
        download_filename = f"{safe_title}.mp4"

        # ── Stream the file with attachment disposition ───────────────────────
        file_handle = open(file_path, 'rb')
        response = FileResponse(
            file_handle,
            content_type='video/mp4',
            as_attachment=True,
            filename=download_filename,
        )
        return response


# ── GET/POST /api/videos/<video_pk>/formats/<format_type>/ ──
class VideoKnowledgeFormatView(APIView):
    """
    Retrieves or generates structured multimodal knowledge canvas representations
    (mindmap, cheatsheet, concept_map, blueprint, timeline) for a video.
    """
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, video_pk, format_type):
        valid_formats = VideoKnowledgeFormat.FormatType.values
        if format_type not in valid_formats:
            return Response(
                {
                    'error': {
                        'code': 'invalid_format',
                        'message': f"Invalid format '{format_type}'. Must be one of: {', '.join(valid_formats)}",
                    }
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            user_video = UserVideo.objects.select_related('video').prefetch_related('cuts').get(
                pk=video_pk,
                user=request.user,
            )
        except UserVideo.DoesNotExist:
            return Response(
                {'error': {'code': 'not_found', 'message': 'Video not found.'}},
                status=status.HTTP_404_NOT_FOUND,
            )

        refresh = request.query_params.get('refresh', '').lower() in ('1', 'true', 'yes')

        if not refresh:
            cached_format = VideoKnowledgeFormat.objects.filter(
                user_video=user_video,
                format_type=format_type,
            ).first()
            if cached_format and cached_format.data:
                raw_data = cached_format.data if isinstance(cached_format.data, dict) else {}
                return Response({
                    'status': 'cached',
                    'format_type': format_type,
                    'central_theme': cached_format.central_theme,
                    'video_title': raw_data.get('video_title', user_video.video.title),
                    'groups': raw_data.get('groups', []),
                    'nodes': raw_data.get('nodes', []),
                    'takeaways': raw_data.get('takeaways', []),
                    'metadata': raw_data.get('metadata', {}),
                    'data': cached_format.data,
                    'updated_at': cached_format.updated_at,
                })

        from .ai_service import generate_video_knowledge_format
        generated_data = generate_video_knowledge_format(user_video, format_type)
        central_theme = generated_data.get('central_theme', user_video.video.title)

        format_record, _ = VideoKnowledgeFormat.objects.update_or_create(
            user_video=user_video,
            format_type=format_type,
            defaults={
                'central_theme': central_theme,
                'data': generated_data,
            },
        )

        raw_data = format_record.data if isinstance(format_record.data, dict) else {}
        return Response({
            'status': 'generated',
            'format_type': format_type,
            'central_theme': format_record.central_theme,
            'video_title': raw_data.get('video_title', user_video.video.title),
            'groups': raw_data.get('groups', []),
            'nodes': raw_data.get('nodes', []),
            'takeaways': raw_data.get('takeaways', []),
            'metadata': raw_data.get('metadata', {}),
            'data': format_record.data,
            'updated_at': format_record.updated_at,
        })

    def post(self, request, video_pk, format_type):
        """Force-regenerate the format."""
        try:
            user_video = UserVideo.objects.select_related('video').prefetch_related('cuts').get(
                pk=video_pk,
                user=request.user,
            )
        except UserVideo.DoesNotExist:
            return Response(
                {'error': {'code': 'not_found', 'message': 'Video not found.'}},
                status=status.HTTP_404_NOT_FOUND,
            )

        from .ai_service import generate_video_knowledge_format
        generated_data = generate_video_knowledge_format(user_video, format_type)
        central_theme = generated_data.get('central_theme', user_video.video.title)

        format_record, _ = VideoKnowledgeFormat.objects.update_or_create(
            user_video=user_video,
            format_type=format_type,
            defaults={
                'central_theme': central_theme,
                'data': generated_data,
            },
        )

        raw_data = format_record.data if isinstance(format_record.data, dict) else {}
        return Response({
            'status': 'regenerated',
            'format_type': format_type,
            'central_theme': format_record.central_theme,
            'video_title': raw_data.get('video_title', user_video.video.title),
            'groups': raw_data.get('groups', []),
            'nodes': raw_data.get('nodes', []),
            'takeaways': raw_data.get('takeaways', []),
            'metadata': raw_data.get('metadata', {}),
            'data': format_record.data,
            'updated_at': format_record.updated_at,
        })


# ── POST /api/videos/<video_pk>/segment-chat/ ───────────────
class SegmentChatView(APIView):
    """
    Grounded conversational AI assistant focused exclusively on a single
    video segment / timestamp window.
    """
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, video_pk):
        try:
            user_video = UserVideo.objects.select_related('video').get(
                pk=video_pk,
                user=request.user,
            )
        except UserVideo.DoesNotExist:
            return Response(
                {'error': {'code': 'not_found', 'message': 'Video not found.'}},
                status=status.HTTP_404_NOT_FOUND,
            )

        start_seconds = int(request.data.get('start_seconds', 0))
        end_seconds = int(request.data.get('end_seconds', 0))
        message = str(request.data.get('message') or request.data.get('query') or '').strip()
        history = request.data.get('history', [])

        if not message:
            return Response(
                {'error': {'code': 'bad_request', 'message': 'Message is required.'}},
                status=status.HTTP_400_BAD_REQUEST,
            )

        from .ai_service import chat_about_video_segment
        reply = chat_about_video_segment(
            user_video=user_video,
            start_seconds=start_seconds,
            end_seconds=end_seconds,
            query=message,
            history=history,
        )

        return Response({
            'reply': reply,
            'start_seconds': start_seconds,
            'end_seconds': end_seconds,
        })


# ── GET/POST /api/videos/<video_pk>/share/ ──────────────────
class UserVideoShareView(APIView):
    """
    Manage public share status and secret share_token for a UserVideo canvas.
    Owner-only endpoint.
    """
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, video_pk):
        try:
            user_video = UserVideo.objects.get(pk=video_pk, user=request.user)
        except UserVideo.DoesNotExist:
            return Response(
                {'error': {'code': 'not_found', 'message': 'Video not found.'}},
                status=status.HTTP_404_NOT_FOUND,
            )
        if not user_video.share_token:
            user_video.share_token = uuid.uuid4()
            user_video.save(update_fields=['share_token'])

        return Response({
            'is_public': user_video.is_public,
            'share_token': str(user_video.share_token),
        })

    def post(self, request, video_pk):
        try:
            user_video = UserVideo.objects.get(pk=video_pk, user=request.user)
        except UserVideo.DoesNotExist:
            return Response(
                {'error': {'code': 'not_found', 'message': 'Video not found.'}},
                status=status.HTTP_404_NOT_FOUND,
            )

        regenerate = request.data.get('regenerate', False)
        is_public = request.data.get('is_public')

        update_fields = []
        if regenerate or not user_video.share_token:
            user_video.share_token = uuid.uuid4()
            update_fields.append('share_token')

        if is_public is not None:
            user_video.is_public = bool(is_public)
            update_fields.append('is_public')

        if update_fields:
            user_video.save(update_fields=update_fields)

        return Response({
            'is_public': user_video.is_public,
            'share_token': str(user_video.share_token),
        })


# ── GET /api/videos/public/canvas/<share_token>/ ────────────
class PublicCanvasDetailView(APIView):
    """
    Public metadata view for a shared read-only canvas.
    Requires no authentication, but requires user_video.is_public = True.
    """
    permission_classes = [permissions.AllowAny]

    def get(self, request, share_token):
        try:
            user_video = UserVideo.objects.select_related('video').get(
                share_token=share_token,
                is_public=True,
            )
        except UserVideo.DoesNotExist:
            return Response(
                {'error': {'code': 'not_found', 'message': 'This canvas is private or does not exist.'}},
                status=status.HTTP_404_NOT_FOUND,
            )

        video = user_video.video
        return Response({
            'share_token': str(user_video.share_token),
            'preferred_format': user_video.preferred_format,
            'video': {
                'id': str(video.id),
                'youtube_id': video.youtube_id,
                'title': video.title,
                'description': video.description,
                'channel_name': video.channel_name,
                'duration_seconds': video.duration_seconds,
                'thumbnail_url': video.thumbnail_url,
            },
        })


# ── GET /api/videos/public/canvas/<share_token>/formats/<format_type>/ ──
class PublicCanvasFormatView(APIView):
    """
    Public read-only knowledge format endpoint for shared canvases.
    Requires no authentication, but requires user_video.is_public = True.
    """
    permission_classes = [permissions.AllowAny]

    def get(self, request, share_token, format_type):
        valid_formats = VideoKnowledgeFormat.FormatType.values
        if format_type not in valid_formats:
            return Response(
                {
                    'error': {
                        'code': 'invalid_format',
                        'message': f"Invalid format '{format_type}'. Must be one of: {', '.join(valid_formats)}",
                    }
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            user_video = UserVideo.objects.select_related('video').prefetch_related('cuts').get(
                share_token=share_token,
                is_public=True,
            )
        except UserVideo.DoesNotExist:
            return Response(
                {'error': {'code': 'not_found', 'message': 'This canvas is private or does not exist.'}},
                status=status.HTTP_404_NOT_FOUND,
            )

        # Retrieve existing format record or generate if missing
        format_record = VideoKnowledgeFormat.objects.filter(
            user_video=user_video,
            format_type=format_type,
        ).first()

        if not format_record:
            from .ai_service import generate_knowledge_format
            format_record = generate_knowledge_format(user_video, format_type)

        raw_data = format_record.data if isinstance(format_record.data, dict) else {}
        return Response({
            'format_type': format_type,
            'central_theme': format_record.central_theme,
            'video_title': raw_data.get('video_title', user_video.video.title),
            'groups': raw_data.get('groups', []),
            'nodes': raw_data.get('nodes', []),
            'takeaways': raw_data.get('takeaways', []),
            'metadata': raw_data.get('metadata', {}),
            'data': format_record.data,
            'updated_at': format_record.updated_at,
        })


# ─────────────────────────────────────────────────────────────────────────────
# Track 2: Export Bundle & Stitched Highlight Reel Views
# ─────────────────────────────────────────────────────────────────────────────

_BUNDLE_JOBS: dict[str, dict] = {}


def _run_bundle_export_in_background(user_video_id: str) -> None:
    from .utils import build_export_bundle_zip
    try:
        user_video = UserVideo.objects.select_related('video').prefetch_related('cuts').get(pk=user_video_id)
        zip_path = build_export_bundle_zip(user_video)
        _BUNDLE_JOBS[str(user_video_id)] = {
            'status': 'ready',
            'path': zip_path,
        }
    except Exception as exc:
        import traceback
        print(f"[bundle-export] ERROR for user_video {user_video_id}: {exc}\n{traceback.format_exc()}")
        _BUNDLE_JOBS[str(user_video_id)] = {
            'status': 'failed',
            'error': str(exc),
        }


class VideoExportBundleView(APIView):
    """
    Trigger generation of a comprehensive ZIP bundle for all approved cuts.
    """
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, video_pk):
        import os
        import threading
        from django.conf import settings as dj_settings

        try:
            user_video = UserVideo.objects.select_related('video').prefetch_related('cuts').get(
                pk=video_pk, user=request.user
            )
        except UserVideo.DoesNotExist:
            return Response(
                {'error': {'code': 'not_found', 'message': 'Video not found.'}},
                status=status.HTTP_404_NOT_FOUND,
            )

        approved_count = user_video.cuts.filter(user_approved=True).count()
        if approved_count == 0:
            return Response(
                {'error': {'code': 'no_approved_cuts', 'message': 'No approved cuts to bundle.'}},
                status=status.HTTP_400_BAD_REQUEST,
            )

        video_id_str = str(user_video.id)
        current_job = _BUNDLE_JOBS.get(video_id_str)
        if current_job and current_job.get('status') == 'processing':
            return Response({
                'status': 'processing',
                'message': 'Export bundle is currently being prepared.',
            }, status=status.HTTP_202_ACCEPTED)

        # Check if already generated and exists
        safe_title = ''.join(
            c if c.isalnum() or c in (' ', '-', '_') else '_'
            for c in (user_video.video.title or 'export')
        ).strip()[:50]
        zip_filename = f"{user_video.id}_{safe_title}_bundle.zip"
        zip_path = str(dj_settings.CUTS_DIR / zip_filename)

        all_ready = not user_video.cuts.filter(user_approved=True).exclude(
            download_status=VideoCut.DownloadStatus.READY
        ).exists()

        if all_ready and os.path.exists(zip_path) and os.path.getsize(zip_path) > 0:
            _BUNDLE_JOBS[video_id_str] = {'status': 'ready', 'path': zip_path}
            return Response({
                'status': 'ready',
                'download_url': f"/api/videos/{video_pk}/export/bundle/download/",
            }, status=status.HTTP_200_OK)

        # Launch background worker
        _BUNDLE_JOBS[video_id_str] = {'status': 'processing'}
        thread = threading.Thread(
            target=_run_bundle_export_in_background,
            args=(video_id_str,),
            daemon=True,
            name=f"bundle-{video_id_str}",
        )
        thread.start()

        return Response({
            'status': 'processing',
            'message': 'Generating export bundle in background.',
        }, status=status.HTTP_202_ACCEPTED)


class VideoExportBundleStatusView(APIView):
    """
    Check the status of the export bundle generation.
    """
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, video_pk):
        import os
        from django.conf import settings as dj_settings

        try:
            user_video = UserVideo.objects.select_related('video').prefetch_related('cuts').get(
                pk=video_pk, user=request.user
            )
        except UserVideo.DoesNotExist:
            return Response(
                {'error': {'code': 'not_found', 'message': 'Video not found.'}},
                status=status.HTTP_404_NOT_FOUND,
            )

        video_id_str = str(user_video.id)
        job = _BUNDLE_JOBS.get(video_id_str)

        # Also check disk directly if job status wasn't tracked in memory
        safe_title = ''.join(
            c if c.isalnum() or c in (' ', '-', '_') else '_'
            for c in (user_video.video.title or 'export')
        ).strip()[:50]
        zip_filename = f"{user_video.id}_{safe_title}_bundle.zip"
        zip_path = str(dj_settings.CUTS_DIR / zip_filename)

        if os.path.exists(zip_path) and os.path.getsize(zip_path) > 0 and (not job or job.get('status') != 'processing'):
            return Response({
                'status': 'ready',
                'download_url': f"/api/videos/{video_pk}/export/bundle/download/",
            }, status=status.HTTP_200_OK)

        if job:
            if job.get('status') == 'ready':
                return Response({
                    'status': 'ready',
                    'download_url': f"/api/videos/{video_pk}/export/bundle/download/",
                }, status=status.HTTP_200_OK)
            elif job.get('status') == 'processing':
                return Response({
                    'status': 'processing',
                }, status=status.HTTP_200_OK)
            elif job.get('status') == 'failed':
                return Response({
                    'status': 'failed',
                    'error': job.get('error', 'Bundle generation failed.'),
                }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

        return Response({
            'status': 'not_started',
        }, status=status.HTTP_200_OK)


class VideoExportBundleDownloadView(APIView):
    """
    Download the generated ZIP bundle file.
    """
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, video_pk):
        import os
        from django.http import FileResponse
        from django.conf import settings as dj_settings

        try:
            user_video = UserVideo.objects.select_related('video').get(
                pk=video_pk, user=request.user
            )
        except UserVideo.DoesNotExist:
            return Response(
                {'error': {'code': 'not_found', 'message': 'Video not found.'}},
                status=status.HTTP_404_NOT_FOUND,
            )

        safe_title = ''.join(
            c if c.isalnum() or c in (' ', '-', '_') else '_'
            for c in (user_video.video.title or 'export')
        ).strip()[:50]
        zip_filename = f"{user_video.id}_{safe_title}_bundle.zip"
        zip_path = str(dj_settings.CUTS_DIR / zip_filename)

        # If not already built, build synchronously if all cuts are ready
        if not os.path.exists(zip_path):
            from .utils import build_export_bundle_zip
            try:
                zip_path = build_export_bundle_zip(user_video)
            except Exception as e:
                return Response(
                    {'error': {'code': 'bundle_failed', 'message': str(e)}},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        download_filename = f"{safe_title}_export_bundle.zip"
        return FileResponse(
            open(zip_path, 'rb'),
            content_type='application/zip',
            as_attachment=True,
            filename=download_filename,
        )


class VideoHighlightDownloadView(APIView):
    """
    Download the stitched highlight reel .mp4 containing all approved clips.
    """
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, video_pk):
        import os
        from django.http import FileResponse
        from django.conf import settings as dj_settings
        from .utils import build_stitched_highlight_reel

        try:
            user_video = UserVideo.objects.select_related('video').prefetch_related('cuts').get(
                pk=video_pk, user=request.user
            )
        except UserVideo.DoesNotExist:
            return Response(
                {'error': {'code': 'not_found', 'message': 'Video not found.'}},
                status=status.HTTP_404_NOT_FOUND,
            )

        safe_title = ''.join(
            c if c.isalnum() or c in (' ', '-', '_') else '_'
            for c in (user_video.video.title or 'highlight')
        ).strip()[:50]
        output_filename = f"highlight_{user_video.id}_{safe_title}.mp4"
        highlight_path = str(dj_settings.CUTS_DIR / output_filename)

        if not os.path.exists(highlight_path):
            try:
                highlight_path = build_stitched_highlight_reel(user_video)
            except Exception as e:
                return Response(
                    {'error': {'code': 'highlight_failed', 'message': str(e)}},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        return FileResponse(
            open(highlight_path, 'rb'),
            content_type='video/mp4',
            as_attachment=True,
            filename=f"{safe_title}_highlight_reel.mp4",
        )



