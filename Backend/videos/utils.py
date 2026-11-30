"""
Utility helpers for the videos app.
"""
import logging
import requests
from django.conf import settings
from django.utils.dateparse import parse_date

from .models import Video

logger = logging.getLogger(__name__)


def _build_fallback_meta(youtube_id: str, fallback_meta: dict | None = None) -> dict:
    """Build safe Video model field defaults from optional caller-supplied metadata."""
    fb = fallback_meta or {}
    return {
        'title':            (fb.get('title') or f'YouTube Video ({youtube_id})')[:500],
        'description':      fb.get('description') or '',
        'thumbnail_url':    (fb.get('thumbnail_url') or f'https://img.youtube.com/vi/{youtube_id}/hqdefault.jpg')[:500],
        'duration_seconds': int(fb.get('duration_seconds') or 0),
        'channel_id':       (fb.get('channel_id') or '')[:50],
        'channel_name':     (fb.get('channel_name') or 'Unknown Channel')[:255],
        'category':         fb.get('category'),
        'published_at':     fb.get('published_at'),
    }


def fetch_or_create_video(youtube_id: str, fallback_meta: dict | None = None) -> Video:
    """
    Return an existing Video record or fetch metadata from the
    YouTube Data API v3 and create a new one.
    Falls back to caller-supplied metadata or minimal stub data when no API key is
    configured or YouTube metadata lookup fails transiently.
    """
    try:
        return Video.objects.get(youtube_id=youtube_id)
    except Video.DoesNotExist:
        pass

    api_key = settings.YOUTUBE_API_KEY
    if api_key:
        try:
            meta = _fetch_youtube_metadata(youtube_id, api_key)
        except ValueError:
            raise
        except Exception as exc:
            logger.warning(
                "YouTube metadata fetch failed for youtube_id=%s (%s); %s",
                youtube_id,
                exc,
                "using caller fallback metadata" if fallback_meta else "no fallback metadata provided",
            )
            if not fallback_meta:
                raise
            meta = _build_fallback_meta(youtube_id, fallback_meta)
    else:
        meta = _build_fallback_meta(youtube_id, fallback_meta)

    return Video.objects.create(youtube_id=youtube_id, **meta)


def _fetch_youtube_metadata(youtube_id: str, api_key: str) -> dict:
    """Call YouTube Data API v3 and parse the response."""
    url = 'https://www.googleapis.com/youtube/v3/videos'
    params = {
        'key':  api_key,
        'id':   youtube_id,
        'part': 'snippet,contentDetails',
    }
    resp = requests.get(url, params=params, timeout=10)
    resp.raise_for_status()
    items = resp.json().get('items', [])

    if not items:
        # Video is private, deleted, or the ID doesn't exist
        raise ValueError(
            'This video could not be found. It may be private, deleted, or the link is incorrect.'
        )

    item     = items[0]
    snippet  = item['snippet']
    details  = item['contentDetails']

    import html

    return {
        'title':            html.unescape(snippet.get('title', '')),
        'description':      html.unescape(snippet.get('description', '')),
        'thumbnail_url':    _best_thumbnail(snippet.get('thumbnails', {})),
        'duration_seconds': _parse_iso_duration(details.get('duration', 'PT0S')),
        'channel_id':       snippet.get('channelId', ''),
        'channel_name':     html.unescape(snippet.get('channelTitle', '')),
        'category':         snippet.get('categoryId'),
        'published_at':     parse_date(snippet.get('publishedAt', '')[:10]) if snippet.get('publishedAt') else None,
    }


def _best_thumbnail(thumbnails: dict) -> str | None:
    for quality in ('maxres', 'standard', 'high', 'medium', 'default'):
        if quality in thumbnails:
            return thumbnails[quality].get('url')
    return None


def _parse_iso_duration(duration: str) -> int:
    """Convert ISO 8601 duration (PT1H2M3S) to total seconds."""
    import re
    match = re.match(
        r'PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?',
        duration,
    )
    if not match:
        return 0
    hours   = int(match.group(1) or 0)
    minutes = int(match.group(2) or 0)
    seconds = int(match.group(3) or 0)
    return hours * 3600 + minutes * 60 + seconds


def download_youtube_audio(youtube_id: str) -> str:
    """
    Download the audio track from a YouTube video using yt-dlp.
    Avoids transcoding by fetching m4a directly (AAC), ensuring it runs without ffmpeg.
    Returns the path of the downloaded file.
    """
    import os
    import tempfile
    import yt_dlp

    video_url = f"https://www.youtube.com/watch?v={youtube_id}"
    temp_dir = tempfile.gettempdir()

    ydl_opts = {
        'format': '139/m4a/bestaudio',
        'outtmpl': os.path.join(temp_dir, f"yt_audio_{youtube_id}.%(ext)s"),
        'quiet': True,
        'no_warnings': True,
    }

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(video_url, download=True)
        file_path = ydl.prepare_filename(info)
        return file_path


def download_youtube_video(
    youtube_id: str,
    output_dir: str,
    start_seconds: int | None = None,
    end_seconds: int | None = None,
) -> str:
    """
    Download the source YouTube video file to output_dir using yt-dlp's native downloader.
    If start_seconds and end_seconds are supplied, downloads only that specific section.

    Uses yt-dlp's internal HTTP downloader (NOT ffmpeg external downloader),
    passing browser cookies and headers to avoid HTTP 403 Forbidden errors.

    Args:
        youtube_id:    The 11-character YouTube video ID.
        output_dir:    Directory where the downloaded file will be saved.
        start_seconds: Optional segment start time in seconds.
        end_seconds:   Optional segment end time in seconds.

    Returns:
        Absolute path of the downloaded .mp4 file.
    """
    import os
    import shutil
    import yt_dlp
    from django.conf import settings as dj_settings

    video_url = f"https://www.youtube.com/watch?v={youtube_id}"
    suffix = f"_{start_seconds}_{end_seconds}" if (start_seconds is not None and end_seconds is not None) else ""
    output_template = os.path.join(output_dir, f"yt_video_{youtube_id}{suffix}.%(ext)s")

    _RETRYABLE = (
        'sign in', 'bot', 'cookie', 'permission denied',
        'could not copy', 'failed to load cookies', 'dpapi', 'decrypt',
        'app-bound', 'locked', 'cannot open', 'sqlite', 'database',
        'access is denied',
    )

    def _is_auth_error(exc: Exception) -> bool:
        return any(kw in str(exc).lower() for kw in _RETRYABLE)

    def _base_opts() -> dict:
        opts = {
            # Prefer 720p/360p pre-merged mp4 for fast download & light bandwidth.
            # Falls back to best available mp4 / best format.
            'format': (
                'best[ext=mp4][height<=720]'
                '/best[ext=mp4][height<=1080]'
                '/best[ext=mp4]'
                '/bestvideo[ext=mp4]+bestaudio[ext=m4a]'
                '/best'
            ),
            'outtmpl': output_template,
            'merge_output_format': 'mp4',
            # Force player clients that stream video data without requiring a GVS PO token.
            # Prevents HTTP 403 Forbidden on default android_vr / mweb clients.
            'extractor_args': {
                'youtube': {
                    'player_client': ['android', 'web', 'ios'],
                },
            },
            'source_address': '0.0.0.0',
            'socket_timeout': 30,
            'retries': 10,
            'fragment_retries': 10,
            'quiet': False,
            'no_warnings': True,
        }
        if shutil.which('node'):
            opts['js_runtimes'] = {'node': {}}
        if start_seconds is not None and end_seconds is not None:
            opts['download_ranges'] = yt_dlp.utils.download_range_func(None, [(start_seconds, end_seconds)])
            opts['force_keyframes_at_cuts'] = True
        return opts

    def _try_download(extra_opts: dict, is_cookie_attempt: bool = False) -> str | None:
        opts = {**_base_opts(), **extra_opts}
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(video_url, download=True)
                file_path = ydl.prepare_filename(info)
                if not os.path.exists(file_path):
                    file_path = os.path.splitext(file_path)[0] + '.mp4'
                if os.path.exists(file_path) and os.path.getsize(file_path) > 0:
                    return file_path
                return None
        except Exception as exc:
            if is_cookie_attempt or _is_auth_error(exc):
                return None   # try next auth method / fallback to no cookies
            raise

    # ── 1. cookies.txt file ───────────────────────────────────────────────────
    cookies_file = str(dj_settings.BASE_DIR / 'yt-cookies.txt')
    if os.path.exists(cookies_file):
        result = _try_download({'cookiefile': cookies_file}, is_cookie_attempt=True)
        if result:
            return result

    # ── 2. Browser cookies (skip locked DBs / DPAPI errors automatically) ────
    for browser in ('firefox', 'brave', 'chrome', 'edge'):
        result = _try_download({'cookiesfrombrowser': (browser,)}, is_cookie_attempt=True)
        if result:
            return result

    # ── 3. No cookies ────────────────────────────────────────────────────────
    result = _try_download({}, is_cookie_attempt=False)
    if result:
        return result

    raise RuntimeError(
        "YouTube download failed. Please export your YouTube cookies:\n"
        "  1. Install 'Get cookies.txt LOCALLY' extension in Chrome/Edge\n"
        "  2. Visit youtube.com while logged in\n"
        "  3. Click the extension → Export → save as  Backend/yt-cookies.txt\n"
        "  4. Retry the cut."
    )


def download_and_cut_youtube_video(
    youtube_id: str,
    start_seconds: int,
    end_seconds: int,
    output_path: str,
) -> str:
    """
    Download only the requested clip segment using yt-dlp native range downloader,
    falling back to full-video download and ffmpeg copy-cut if range extraction is unavailable.

    Args:
        youtube_id:    11-character YouTube video ID.
        start_seconds: Clip start time in whole seconds.
        end_seconds:   Clip end time in whole seconds.
        output_path:   Full path where the .mp4 should be written.

    Returns:
        output_path on success.
    """
    import os
    import shutil
    import tempfile

    temp_dir = tempfile.mkdtemp(prefix='ytcutter_')
    try:
        # Step 1: Fast section download directly for the requested time range
        try:
            downloaded = download_youtube_video(
                youtube_id=youtube_id,
                output_dir=temp_dir,
                start_seconds=start_seconds,
                end_seconds=end_seconds,
            )
            if os.path.exists(downloaded) and os.path.getsize(downloaded) > 0:
                shutil.copy2(downloaded, output_path)
                return output_path
        except Exception as section_err:
            print(f"[download_and_cut] Fast section download fallback: {section_err}")

        # Step 2: Fallback — download full video locally and cut with ffmpeg
        source_path = download_youtube_video(youtube_id, temp_dir)
        cut_video_segment(source_path, start_seconds, end_seconds, output_path)
        return output_path
    finally:
        # Step 3: Clean up temp directory
        try:
            shutil.rmtree(temp_dir, ignore_errors=True)
        except OSError:
            pass




def cut_video_segment(input_path: str, start_seconds: int, end_seconds: int, output_path: str) -> str:
    """
    Extract a segment from a video file using ffmpeg stream-copy (no re-encode).

    Stream-copy is fast (1–3 seconds regardless of clip length) and
    lossless. The cut snaps to the nearest preceding keyframe so the
    actual start may be a couple of seconds earlier than requested —
    this is expected behaviour with copy-cut mode.

    Args:
        input_path:    Absolute path to the source .mp4 file.
        start_seconds: Segment start time in whole seconds.
        end_seconds:   Segment end time in whole seconds.
        output_path:   Where to write the clipped .mp4.

    Returns:
        output_path (same value passed in) on success.

    Raises:
        RuntimeError: if ffmpeg exits with a non-zero return code.
    """
    import subprocess
    import shutil

    ffmpeg_bin = shutil.which('ffmpeg') or 'ffmpeg'
    duration   = end_seconds - start_seconds

    cmd = [
        ffmpeg_bin,
        '-y',                        # overwrite output without asking
        '-ss', str(start_seconds),   # fast seek BEFORE -i (keyframe-accurate)
        '-i', input_path,
        '-t', str(duration),         # duration to keep
        '-c', 'copy',                # stream-copy: no re-encode
        '-movflags', '+faststart',   # optimise for web streaming
        output_path,
    ]

    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(
            f"ffmpeg failed (exit {result.returncode}):\n{result.stderr[-2000:]}"
        )
    return output_path


def stitch_video_segments(segment_paths: list[str], output_path: str) -> str:
    """
    Concatenate multiple .mp4 video segments into a single video file using FFmpeg.
    First tries fast stream-copy (-c copy) via concat demuxer.
    If stream-copy fails due to codec/timestamp mismatch, falls back to ultrafast re-encode.
    """
    import subprocess
    import shutil
    import os
    import tempfile

    if not segment_paths:
        raise ValueError("No video segments provided to stitch.")

    if len(segment_paths) == 1:
        shutil.copy2(segment_paths[0], output_path)
        return output_path

    ffmpeg_bin = shutil.which('ffmpeg') or 'ffmpeg'
    with tempfile.NamedTemporaryFile(mode='w', suffix='.txt', delete=False, encoding='utf-8') as f:
        list_file_path = f.name
        for p in segment_paths:
            normalized = os.path.abspath(p).replace('\\', '/').replace("'", "'\\''")
            f.write(f"file '{normalized}'\n")

    try:
        # Attempt 1: Fast stream-copy (lossless, instant)
        cmd_copy = [
            ffmpeg_bin,
            '-y',
            '-f', 'concat',
            '-safe', '0',
            '-i', list_file_path,
            '-c', 'copy',
            '-movflags', '+faststart',
            output_path,
        ]
        result = subprocess.run(cmd_copy, capture_output=True, text=True)
        if result.returncode == 0 and os.path.exists(output_path) and os.path.getsize(output_path) > 0:
            return output_path

        # Attempt 2: Transcode fallback (handles stream discontinuities)
        cmd_transcode = [
            ffmpeg_bin,
            '-y',
            '-f', 'concat',
            '-safe', '0',
            '-i', list_file_path,
            '-c:v', 'libx264',
            '-preset', 'ultrafast',
            '-crf', '22',
            '-c:a', 'aac',
            '-b:a', '128k',
            '-movflags', '+faststart',
            output_path,
        ]
        result_fallback = subprocess.run(cmd_transcode, capture_output=True, text=True)
        if result_fallback.returncode != 0:
            raise RuntimeError(
                f"FFmpeg stitch failed (exit {result_fallback.returncode}):\n{result_fallback.stderr[-2000:]}"
            )
        return output_path
    finally:
        try:
            if os.path.exists(list_file_path):
                os.remove(list_file_path)
        except OSError:
            pass


def batch_process_approved_cuts(user_video) -> list[str]:
    """
    Ensure all approved cuts for the UserVideo are downloaded and cut on disk.
    If multiple cuts need processing, downloads the YouTube source video ONCE
    and extracts all segments locally in a single pass.

    Returns a list of absolute paths to all approved cut files in cut_order.
    """
    import os
    import shutil
    import tempfile
    from django.conf import settings as dj_settings
    from .models import VideoCut

    approved_cuts = list(
        user_video.cuts.filter(user_approved=True).order_by('cut_order')
    )
    if not approved_cuts:
        return []

    cuts_dir = dj_settings.CUTS_DIR
    os.makedirs(cuts_dir, exist_ok=True)

    needed_cuts = []
    cut_file_paths = []

    for cut in approved_cuts:
        safe_title = ''.join(
            c if c.isalnum() or c in ('-', '_') else '_'
            for c in (cut.title or f'cut_{cut.cut_order}')
        )[:40]
        filename = f"{cut.id}_{safe_title}.mp4"
        file_path = str(cuts_dir / filename)

        if os.path.exists(file_path) and os.path.getsize(file_path) > 0:
            if cut.download_status != VideoCut.DownloadStatus.READY:
                cut.download_url = f"{dj_settings.MEDIA_URL}cuts/{filename}"
                cut.download_status = VideoCut.DownloadStatus.READY
                cut.save(update_fields=['download_url', 'download_status'])
            cut_file_paths.append(file_path)
        else:
            needed_cuts.append((cut, file_path, filename))

    if not needed_cuts:
        return cut_file_paths

    for cut, _, _ in needed_cuts:
        cut.download_status = VideoCut.DownloadStatus.PROCESSING
        cut.save(update_fields=['download_status'])

    temp_dir = tempfile.mkdtemp(prefix='ytcutter_batch_')
    try:
        source_path = download_youtube_video(user_video.video.youtube_id, temp_dir)
        for cut, out_path, filename in needed_cuts:
            try:
                cut_video_segment(
                    source_path,
                    int(cut.start_seconds),
                    int(cut.end_seconds),
                    out_path,
                )
                cut.download_url = f"{dj_settings.MEDIA_URL}cuts/{filename}"
                cut.download_status = VideoCut.DownloadStatus.READY
                cut.save(update_fields=['download_url', 'download_status'])
            except Exception as e:
                print(f"[batch-cut] Failed cut {cut.id}: {e}")
                cut.download_status = VideoCut.DownloadStatus.FAILED
                cut.save(update_fields=['download_status'])
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)

    result_paths = []
    for cut in approved_cuts:
        cut.refresh_from_db()
        if cut.download_status == VideoCut.DownloadStatus.READY:
            safe_title = ''.join(
                c if c.isalnum() or c in ('-', '_') else '_'
                for c in (cut.title or f'cut_{cut.cut_order}')
            )[:40]
            filename = f"{cut.id}_{safe_title}.mp4"
            p = str(cuts_dir / filename)
            if os.path.exists(p) and os.path.getsize(p) > 0:
                result_paths.append(p)
    return result_paths


def build_stitched_highlight_reel(user_video) -> str:
    """
    Ensure all approved cuts are generated, then stitch them into a single highlight reel video.
    Returns the absolute path to the stitched .mp4 file.
    """
    import os
    from django.conf import settings as dj_settings

    segment_paths = batch_process_approved_cuts(user_video)
    if not segment_paths:
        raise ValueError("No approved cuts available to stitch.")

    safe_title = ''.join(
        c if c.isalnum() or c in ('-', '_') else '_'
        for c in (user_video.video.title or 'highlight')
    )[:40]
    output_filename = f"highlight_{user_video.id}_{safe_title}.mp4"
    output_path = str(dj_settings.CUTS_DIR / output_filename)

    stitch_video_segments(segment_paths, output_path)
    return output_path


def build_export_bundle_zip(user_video) -> str:
    """
    Creates a comprehensive ZIP export bundle containing:
      1. Individual approved .mp4 cut clips in /clips
      2. Stitched highlight reel .mp4 in /highlight
      3. Full transcript (.txt & .md) in /transcripts
      4. Knowledge canvas summaries (.md) in /canvas
      5. README.txt overview
    Returns the absolute path to the generated .zip file.
    """
    import os
    import zipfile
    from datetime import datetime
    from django.conf import settings as dj_settings
    from .models import VideoCut, VideoKnowledgeFormat

    safe_title = ''.join(
        c if c.isalnum() or c in (' ', '-', '_') else '_'
        for c in (user_video.video.title or 'export')
    ).strip()[:50]

    zip_filename = f"{user_video.id}_{safe_title}_bundle.zip"
    zip_path = str(dj_settings.CUTS_DIR / zip_filename)

    approved_cuts = list(user_video.cuts.filter(user_approved=True).order_by('cut_order'))
    if not approved_cuts:
        raise ValueError("No approved cuts to export in bundle.")

    # 1. Batch process all approved cuts
    segment_paths = batch_process_approved_cuts(user_video)

    # 2. Build highlight reel
    highlight_path = None
    if segment_paths:
        try:
            highlight_path = build_stitched_highlight_reel(user_video)
        except Exception as e:
            print(f"[bundle] Could not generate highlight reel: {e}")

    # 3. Create zip archive
    with zipfile.ZipFile(zip_path, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
        # Add clips
        for idx, (cut, seg_path) in enumerate(zip(approved_cuts, segment_paths), start=1):
            if os.path.exists(seg_path):
                clip_title = ''.join(
                    c if c.isalnum() or c in (' ', '-', '_') else '_'
                    for c in (cut.title or f"clip_{idx}")
                ).strip()[:40]
                arcname = f"clips/{idx:02d}_{clip_title}.mp4"
                zf.write(seg_path, arcname=arcname)

        # Add highlight reel
        if highlight_path and os.path.exists(highlight_path):
            zf.write(highlight_path, arcname=f"highlight/{safe_title}_highlight_reel.mp4")

        # Add transcript files
        transcription = getattr(user_video, 'transcription', None)
        if transcription:
            if transcription.full_text:
                zf.writestr("transcripts/transcript.txt", transcription.full_text)

            segments = transcription.segments.all().order_by('segment_order')
            if segments.exists():
                md_lines = [
                    f"# Transcript: {user_video.video.title}",
                    f"**Source:** https://youtube.com/watch?v={user_video.video.youtube_id}",
                    f"**Exported:** {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n",
                    "## Segments\n",
                ]
                for s in segments:
                    m_start = int(s.start_seconds // 60)
                    s_start = int(s.start_seconds % 60)
                    m_end = int(s.end_seconds // 60)
                    s_end = int(s.end_seconds % 60)
                    ts = f"[{m_start:02d}:{s_start:02d} – {m_end:02d}:{s_end:02d}]"
                    md_lines.append(f"### {ts}\n{s.text}\n")
                zf.writestr("transcripts/transcript.md", "\n".join(md_lines))

        # Add canvas summaries
        formats = VideoKnowledgeFormat.objects.filter(user_video=user_video)
        for fmt in formats:
            data = fmt.data if isinstance(fmt.data, dict) else {}
            title = data.get('video_title', user_video.video.title)
            canvas_lines = [
                f"# {fmt.format_type.upper()}: {title}",
                f"**Theme:** {fmt.central_theme or 'N/A'}\n",
            ]
            if 'takeaways' in data and data['takeaways']:
                canvas_lines.append("## Key Takeaways")
                for item in data['takeaways']:
                    canvas_lines.append(f"- {item}")
                canvas_lines.append("")
            if 'nodes' in data and data['nodes']:
                canvas_lines.append("## Concepts & Nodes")
                for node in data['nodes']:
                    label = node.get('label') or node.get('title') or 'Node'
                    desc = node.get('description') or node.get('summary') or ''
                    canvas_lines.append(f"- **{label}**: {desc}")
                canvas_lines.append("")
            zf.writestr(f"canvas/{fmt.format_type}.md", "\n".join(canvas_lines))

        # Add README overview
        total_duration = sum(c.end_seconds - c.start_seconds for c in approved_cuts)
        readme_content = f"""VidMind AI Video Export Bundle
===============================
Title: {user_video.video.title}
Channel: {user_video.video.channel_name or 'N/A'}
YouTube URL: https://youtube.com/watch?v={user_video.video.youtube_id}
Export Date: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}

Summary:
- Total Approved Clips: {len(approved_cuts)}
- Total Curated Duration: {total_duration // 60}m {total_duration % 60}s
- Highlight Reel Included: {'Yes' if highlight_path else 'No'}

Contents of this Archive:
1. /clips       — Individual high-quality .mp4 segments for each approved cut.
2. /highlight   — Single seamless continuous stitched video of all clips.
3. /transcripts — Plain text and timestamped Markdown transcript.
4. /canvas      — Formatted Markdown notes from your visual knowledge maps.

Generated with VidMind AI.
"""
        zf.writestr("README.txt", readme_content)

    return zip_path

