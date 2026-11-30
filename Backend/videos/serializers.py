import logging
from rest_framework import serializers
from .models import Video, UserVideo, VideoCut, Transcription, TranscriptSegment

logger = logging.getLogger(__name__)


# ── Video (shared metadata) ────────────────────────────────
class VideoSerializer(serializers.ModelSerializer):
    class Meta:
        model  = Video
        fields = (
            'id', 'youtube_id', 'title', 'description',
            'thumbnail_url', 'duration_seconds',
            'channel_id', 'channel_name', 'category',
            'published_at', 'created_at',
        )
        read_only_fields = fields


# ── TranscriptSegment ──────────────────────────────────────
class TranscriptSegmentSerializer(serializers.ModelSerializer):
    class Meta:
        model  = TranscriptSegment
        fields = (
            'id', 'segment_order', 'start_seconds',
            'end_seconds', 'text', 'confidence_score',
        )


# ── Transcription (with nested segments) ──────────────────
class TranscriptionSerializer(serializers.ModelSerializer):
    segments = TranscriptSegmentSerializer(many=True, read_only=True)

    class Meta:
        model  = Transcription
        fields = (
            'id', 'language_code', 'full_text', 'status',
            'export_url_txt', 'export_url_pdf', 'export_url_md',
            'completed_at', 'created_at', 'segments',
        )
        read_only_fields = fields


# ── VideoCut ───────────────────────────────────────────────
class VideoCutSerializer(serializers.ModelSerializer):
    duration_seconds = serializers.IntegerField(read_only=True)  # property

    class Meta:
        model  = VideoCut
        fields = (
            'id', 'cut_order', 'start_seconds', 'end_seconds',
            'duration_seconds', 'title', 'ai_rationale',
            'ai_suggested', 'is_fallback', 'user_approved',
            'download_url', 'download_status',
            'created_at', 'updated_at',
        )
        read_only_fields = (
            'id', 'cut_order', 'duration_seconds',
            'ai_suggested', 'is_fallback', 'download_url', 'download_status',
            'created_at', 'updated_at',
        )

    def validate(self, attrs):
        start = attrs.get('start_seconds', getattr(self.instance, 'start_seconds', None))
        end   = attrs.get('end_seconds',   getattr(self.instance, 'end_seconds',   None))
        if start is not None and end is not None and end <= start:
            raise serializers.ValidationError('end_seconds must be greater than start_seconds.')
        return attrs


# ── UserVideo (list / detail) ──────────────────────────────
class UserVideoSerializer(serializers.ModelSerializer):
    video = VideoSerializer(read_only=True)
    cuts  = VideoCutSerializer(many=True, read_only=True)
    youtube_id  = serializers.CharField(write_only=True, help_text='YouTube video ID to save')
    title            = serializers.CharField(write_only=True, required=False, allow_blank=True, allow_null=True)
    channel_name     = serializers.CharField(write_only=True, required=False, allow_blank=True, allow_null=True)
    duration_seconds = serializers.IntegerField(write_only=True, required=False, allow_null=True)
    thumbnail_url    = serializers.CharField(write_only=True, required=False, allow_blank=True, allow_null=True)

    class Meta:
        model  = UserVideo
        fields = (
            'id', 'video', 'cuts', 'youtube_id', 'transcription_mode',
            'preferred_format', 'storage_type', 'file_url',
            'processing_status', 'processing_stage', 'saved_at', 'last_accessed_at',
            'is_public', 'share_token',
            'title', 'channel_name', 'duration_seconds', 'thumbnail_url',
        )
        read_only_fields = (
            'id', 'video', 'cuts', 'file_url',
            'processing_status', 'processing_stage', 'saved_at', 'last_accessed_at',
            'share_token',
        )

    def validate_storage_type(self, value):
        if value == UserVideo.StorageType.SERVER:
            from billing.services import UsageService
            request = self.context.get('request')
            if request and hasattr(request, 'user') and not UsageService.is_premium(request.user):
                raise serializers.ValidationError('Server file storage requires a Premium subscription.')
        return value

    def create(self, validated_data):
        youtube_id         = validated_data.pop('youtube_id').strip()
        fallback_title     = validated_data.pop('title', None)
        fallback_channel   = validated_data.pop('channel_name', None)
        fallback_duration  = validated_data.pop('duration_seconds', None)
        fallback_thumbnail = validated_data.pop('thumbnail_url', None)
        fallback_meta = None
        if fallback_title or fallback_channel or fallback_thumbnail or fallback_duration is not None:
            fallback_meta = {
                'title': fallback_title,
                'channel_name': fallback_channel,
                'duration_seconds': fallback_duration,
                'thumbnail_url': fallback_thumbnail,
            }

        transcription_mode = validated_data.get('transcription_mode', UserVideo.TranscriptionMode.STANDARD)
        preferred_format   = validated_data.get('preferred_format', UserVideo.PreferredFormat.STANDARD)
        user               = self.context['request'].user

        # If user requested Extended (Gemini Studio) transcription, deduct 1 credit
        if transcription_mode == UserVideo.TranscriptionMode.EXTENDED:
            from billing.services import UsageService
            from django.core.exceptions import PermissionDenied
            try:
                UsageService.check_and_deduct_credits(user, 1, 'extended_transcription')
            except PermissionDenied as exc:
                raise serializers.ValidationError({'credits': str(exc)})

        # Get or create the shared Video record
        from .utils import fetch_or_create_video
        try:
            video = fetch_or_create_video(youtube_id, fallback_meta=fallback_meta)
        except ValueError as exc:
            raise serializers.ValidationError({'youtube_id': str(exc)})
        except Exception as exc:
            logger.exception("Failed to fetch/create video for youtube_id=%s: %s", youtube_id, exc)
            raise serializers.ValidationError({
                'youtube_id': 'Could not fetch video information. Please check the link and try again.'
            })

        user_video, created = UserVideo.objects.get_or_create(
            user=user,
            video=video,
            defaults={
                'storage_type': validated_data.get('storage_type', UserVideo.StorageType.REFERENCE),
                'transcription_mode': transcription_mode,
                'preferred_format': preferred_format,
            },
        )

        if not created and 'preferred_format' in validated_data:
            user_video.preferred_format = validated_data['preferred_format']
            user_video.save(update_fields=['preferred_format'])

        if created:
            from .processing_pipeline import trigger_processing_if_needed
            trigger_processing_if_needed(user_video)

        return user_video


# ── UserVideo detail (includes cuts + transcription) ──────
class UserVideoDetailSerializer(UserVideoSerializer):
    transcription = TranscriptionSerializer(read_only=True)

    class Meta(UserVideoSerializer.Meta):
        fields = UserVideoSerializer.Meta.fields + ('transcription',)
