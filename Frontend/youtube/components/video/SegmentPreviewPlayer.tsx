// components/video/SegmentPreviewPlayer.tsx
//
// A floating overlay that sequences through multiple approved VideoCut segments
// using the YouTube IFrame API — no page navigation, no extra server calls.
//
// The workspace already loads the YT script tag with a singleton guard
// (ytApiLoaded + ytCallbacks queue). We can't import those private module
// vars, so we replicate the same singleton pattern here using the same
// DOM element id ('yt-api') as the deduplication key — the browser skips
// duplicate script tags with the same src, and onYouTubeIframeAPIReady fires
// only once because whichever module wins will drain all callbacks.

import { useEffect, useRef, useState, useCallback } from 'react'
import {
  X,
  Play,
  Pause,
  SkipBack,
  SkipForward,
  CheckCircle2,
  Download,
  Loader2,
} from 'lucide-react'
import { cn } from '@/utils/cn'
import { apiClient } from '@/utils/apiClient'
import type { VideoCut } from '@/types'

// ── Types ───────────────────────────────────────────────────

interface SPYTPlayer {
  playVideo:      ()                             => void
  pauseVideo:     ()                             => void
  seekTo:         (s: number, allowSeekAhead: boolean) => void
  getCurrentTime: ()                             => number
  getDuration:    ()                             => number
  getPlayerState: ()                             => number
  destroy:        ()                             => void
}

// ── Singleton YT loader (deduplicates with the workspace page) ──

let _spYtLoaded = false
const _spYtCallbacks: Array<() => void> = []

function loadYTApiForSP(cb: () => void) {
  if (typeof window === 'undefined') return
  if (_spYtLoaded || (window as any).YT?.Player) {
    _spYtLoaded = true
    cb()
    return
  }
  _spYtCallbacks.push(cb)
  // Reuse the same script element id the workspace uses so there's only ever
  // one <script> tag in the DOM regardless of which loads first.
  if (document.getElementById('yt-api')) return
  const s   = document.createElement('script')
  s.id      = 'yt-api'
  s.src     = 'https://www.youtube.com/iframe_api'
  document.head.appendChild(s)
  ;(window as any).onYouTubeIframeAPIReady = () => {
    _spYtLoaded = true
    _spYtCallbacks.forEach((fn) => fn())
    _spYtCallbacks.length = 0
  }
}

// ── Helpers ──────────────────────────────────────────────────

function fmt(s: number): string {
  const h   = Math.floor(s / 3600)
  const m   = Math.floor((s % 3600) / 60)
  const sec = Math.floor(s % 60)
  if (h > 0) return `${h}:${String(m).padStart(2, '0')}:${String(sec).padStart(2, '0')}`
  return `${m}:${String(sec).padStart(2, '0')}`
}

// ── Props ─────────────────────────────────────────────────────

export interface SegmentPreviewPlayerProps {
  youtubeId: string
  cuts:      VideoCut[]   // all cuts; we filter to approved internally
  onClose:   () => void
  userVideoId?: string
  className?: string
}

// ── Component ─────────────────────────────────────────────────

export default function SegmentPreviewPlayer({
  youtubeId,
  cuts,
  onClose,
  userVideoId,
  className,
}: SegmentPreviewPlayerProps) {
  // Sort and filter approved cuts once
  const queue = cuts
    .filter((c) => c.user_approved)
    .sort((a, b) => a.cut_order - b.cut_order)

  const totalDuration = queue.reduce(
    (sum, c) => sum + Math.max(0, c.end_seconds - c.start_seconds),
    0,
  )

  const playerRef    = useRef<SPYTPlayer | null>(null)
  const intervalRef  = useRef<ReturnType<typeof setInterval> | null>(null)
  const indexRef     = useRef(0)   // shadow of currentIndex for interval closure

  const [isReady,       setIsReady]       = useState(false)
  const [isPlaying,     setIsPlaying]     = useState(false)
  const [currentIndex,  setCurrentIndex]  = useState(0)
  const [elapsed,       setElapsed]       = useState(0)   // global preview time (sec)
  const [isComplete,    setIsComplete]    = useState(false)
  const [isDownloadingHighlight, setIsDownloadingHighlight] = useState(false)

  const handleDownloadHighlight = async () => {
    if (!userVideoId || isDownloadingHighlight) return
    setIsDownloadingHighlight(true)
    try {
      const res = await apiClient.get(`/videos/${userVideoId}/export/highlight/`, {
        responseType: 'blob',
      })
      const blob = new Blob([res.data], { type: 'video/mp4' })
      const url = window.URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href = url
      link.setAttribute('download', `highlight_reel.mp4`)
      document.body.appendChild(link)
      link.click()
      link.remove()
      window.URL.revokeObjectURL(url)
    } catch (e) {
      console.error('Highlight download failed', e)
    } finally {
      setIsDownloadingHighlight(false)
    }
  }

  // ── Advance to next cut ──────────────────────────────────────

  const advanceToNext = useCallback(() => {
    const nextIdx = indexRef.current + 1
    if (nextIdx < queue.length) {
      indexRef.current = nextIdx
      setCurrentIndex(nextIdx)
      playerRef.current?.seekTo(queue[nextIdx].start_seconds, true)
      playerRef.current?.playVideo()
    } else {
      setIsComplete(true)
      setIsPlaying(false)
      playerRef.current?.pauseVideo()
      if (intervalRef.current) clearInterval(intervalRef.current)
    }
  }, [queue])

  // ── Polling interval — checks segment end boundary ───────────

  const startPolling = useCallback(() => {
    if (intervalRef.current) clearInterval(intervalRef.current)
    intervalRef.current = setInterval(() => {
      const t = playerRef.current?.getCurrentTime() ?? 0
      const cut = queue[indexRef.current]
      if (!cut) return

      // Accumulate global elapsed: sum of fully-played cuts + time into current
      const precedingDuration = queue
        .slice(0, indexRef.current)
        .reduce((s, c) => s + Math.max(0, c.end_seconds - c.start_seconds), 0)
      const intoThisCut = Math.max(0, t - cut.start_seconds)
      setElapsed(precedingDuration + intoThisCut)

      // Did we reach (or pass) the end of this cut?
      if (t >= cut.end_seconds - 0.25) {
        advanceToNext()
      }
    }, 250)
  }, [queue, advanceToNext])

  const stopPolling = useCallback(() => {
    if (intervalRef.current) {
      clearInterval(intervalRef.current)
      intervalRef.current = null
    }
  }, [])

  // ── Mount: load YT API and create player ─────────────────────

  useEffect(() => {
    if (queue.length === 0) return

    loadYTApiForSP(() => {
      const yt = (window as any).YT
      if (!yt?.Player) return
      playerRef.current = new yt.Player('sp-yt-container', {
        videoId: youtubeId,
        playerVars: { controls: 0, disablekb: 1, modestbranding: 1, rel: 0 },
        events: {
          onReady: (e: { target: SPYTPlayer }) => {
            playerRef.current = e.target
            // Seek to first cut start and auto-play
            e.target.seekTo(queue[0].start_seconds, true)
            e.target.playVideo()
            setIsReady(true)
          },
          onStateChange: (e: { data: number }) => {
            const playing = e.data === (yt.PlayerState?.PLAYING ?? 1)
            setIsPlaying(playing)
            if (playing) {
              startPolling()
            } else {
              stopPolling()
            }
          },
        },
      })
    })

    return () => {
      stopPolling()
      playerRef.current?.destroy()
      playerRef.current = null
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [youtubeId])

  // ── Controls ─────────────────────────────────────────────────

  const togglePlay = () => {
    if (!isReady) return
    if (isComplete) {
      // Restart preview
      indexRef.current = 0
      setCurrentIndex(0)
      setElapsed(0)
      setIsComplete(false)
      playerRef.current?.seekTo(queue[0].start_seconds, true)
      playerRef.current?.playVideo()
      return
    }
    isPlaying ? playerRef.current?.pauseVideo() : playerRef.current?.playVideo()
  }

  const skipPrev = () => {
    if (!isReady || currentIndex === 0) return
    const prevIdx = currentIndex - 1
    indexRef.current = prevIdx
    setCurrentIndex(prevIdx)
    setIsComplete(false)
    playerRef.current?.seekTo(queue[prevIdx].start_seconds, true)
    playerRef.current?.playVideo()
  }

  const skipNext = () => {
    if (!isReady) return
    setIsComplete(false)
    advanceToNext()
  }

  // ── Progress bar math ─────────────────────────────────────────

  const progressPct = totalDuration > 0 ? (elapsed / totalDuration) * 100 : 0

  // ── Empty state ───────────────────────────────────────────────

  if (queue.length === 0) {
    return (
      <div className={cn('fixed inset-0 z-50 flex items-center justify-center bg-black/80', className)}>
        <div className="bg-[var(--color-bg-primary)] rounded-2xl p-8 max-w-sm w-full text-center shadow-2xl">
          <p className="text-heading-md text-[var(--color-text-primary)] mb-2">No approved clips</p>
          <p className="text-body-sm text-[var(--color-text-secondary)] mb-6">
            Approve at least one cut to start the preview.
          </p>
          <button
            onClick={onClose}
            className="px-5 py-2 rounded-xl bg-primary-600 text-white text-body-sm font-semibold hover:bg-primary-700 transition-colors"
          >
            Close
          </button>
        </div>
      </div>
    )
  }

  const activeCut = queue[currentIndex]

  return (
    <div
      className={cn(
        'fixed inset-0 z-50 flex flex-col items-center justify-center bg-black/90 p-4',
        className,
      )}
      role="dialog"
      aria-modal="true"
      aria-label="Segment preview player"
    >
      <div className="w-full max-w-3xl flex flex-col gap-4">

        {/* ── Header ── */}
        <div className="flex items-center justify-between">
          <div className="flex flex-col gap-0.5">
            <p className="text-white text-body-sm font-semibold">
              {isComplete
                ? 'Preview complete'
                : `Clip ${currentIndex + 1} of ${queue.length}`}
            </p>
            {!isComplete && (
              <p className="text-white/60 text-caption truncate max-w-xs">
                {activeCut.title ?? `Segment ${currentIndex + 1}`}
              </p>
            )}
          </div>
          <button
            onClick={onClose}
            className="w-9 h-9 rounded-full border border-white/20 flex items-center justify-center text-white/70 hover:text-white hover:bg-white/10 transition-colors"
            aria-label="Close preview"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* ── Video iframe container ── */}
        <div className="relative bg-black rounded-xl overflow-hidden aspect-video w-full shadow-2xl">
          <div id="sp-yt-container" className="w-full h-full" />

          {/* Loading overlay */}
          {!isReady && (
            <div className="absolute inset-0 bg-black flex items-center justify-center">
              <div className="w-8 h-8 border-2 border-white/30 border-t-white rounded-full animate-spin" />
            </div>
          )}

          {/* Complete overlay */}
          {isComplete && (
            <div className="absolute inset-0 bg-black/75 flex flex-col items-center justify-center gap-3 p-4 text-center">
              <CheckCircle2 className="w-12 h-12 text-emerald-400" />
              <p className="text-white font-semibold text-lg">All clips played</p>
              <div className="flex items-center gap-3 mt-2 flex-wrap justify-center">
                <button
                  onClick={togglePlay}
                  className="px-4 py-2 rounded-xl bg-white text-black text-body-sm font-semibold hover:bg-white/90 transition-colors"
                >
                  Replay from start
                </button>
                {userVideoId && (
                  <button
                    onClick={handleDownloadHighlight}
                    disabled={isDownloadingHighlight}
                    className="px-4 py-2 rounded-xl bg-primary-600 text-white text-body-sm font-semibold hover:bg-primary-700 transition-colors flex items-center gap-2 disabled:opacity-50"
                  >
                    {isDownloadingHighlight ? (
                      <Loader2 className="w-4 h-4 animate-spin" />
                    ) : (
                      <Download className="w-4 h-4" />
                    )}
                    <span>{isDownloadingHighlight ? 'Stitching…' : 'Download Highlight Reel'}</span>
                  </button>
                )}
              </div>
            </div>
          )}
        </div>

        {/* ── Global progress bar ── */}
        <div className="flex flex-col gap-2">
          {/* Segment markers */}
          <div className="relative h-1.5 bg-white/15 rounded-full overflow-hidden">
            {/* Filled portion */}
            <div
              className="absolute inset-y-0 left-0 bg-primary-500 transition-none"
              style={{ width: `${progressPct}%` }}
            />
            {/* Segment dividers */}
            {(() => {
              let accum = 0
              return queue.slice(0, -1).map((c, i) => {
                accum += c.end_seconds - c.start_seconds
                const pct = totalDuration > 0 ? (accum / totalDuration) * 100 : 0
                return (
                  <div
                    key={c.id}
                    className="absolute inset-y-0 w-px bg-white/40"
                    style={{ left: `${pct}%` }}
                    aria-hidden="true"
                  />
                )
              })
            })()}
          </div>

          {/* Time display */}
          <div className="flex items-center justify-between text-caption text-white/50 tabular-nums">
            <span>{fmt(elapsed)}</span>
            <span>{fmt(totalDuration)}</span>
          </div>
        </div>

        {/* ── Clip thumbnails / index strip ── */}
        <div className="flex gap-1.5 overflow-x-auto pb-1 scrollbar-none">
          {queue.map((c, i) => (
            <button
              key={c.id}
              onClick={() => {
                if (!isReady) return
                indexRef.current = i
                setCurrentIndex(i)
                setIsComplete(false)
                playerRef.current?.seekTo(c.start_seconds, true)
                playerRef.current?.playVideo()
              }}
              title={c.title ?? `Clip ${i + 1}`}
              className={cn(
                'shrink-0 px-2.5 py-1 rounded-lg text-[11px] font-medium transition-colors border',
                i === currentIndex && !isComplete
                  ? 'bg-primary-600 text-white border-primary-500'
                  : 'bg-white/10 text-white/60 border-white/10 hover:bg-white/20 hover:text-white/90',
              )}
            >
              {i + 1}
            </button>
          ))}
        </div>

        {/* ── Controls ── */}
        <div className="flex items-center justify-center gap-5">
          <button
            onClick={skipPrev}
            disabled={!isReady || currentIndex === 0}
            className="w-10 h-10 rounded-full flex items-center justify-center text-white/70 hover:text-white hover:bg-white/10 transition-colors disabled:opacity-30 disabled:cursor-not-allowed"
            aria-label="Previous clip"
          >
            <SkipBack className="w-5 h-5" />
          </button>

          <button
            onClick={togglePlay}
            disabled={!isReady}
            className="w-14 h-14 rounded-full bg-white flex items-center justify-center text-black hover:bg-white/90 transition-colors disabled:opacity-40 disabled:cursor-not-allowed shadow-lg"
            aria-label={isPlaying ? 'Pause' : isComplete ? 'Replay' : 'Play'}
          >
            {isPlaying
              ? <Pause className="w-6 h-6" />
              : <Play  className="w-6 h-6 ml-0.5" />
            }
          </button>

          <button
            onClick={skipNext}
            disabled={!isReady || isComplete}
            className="w-10 h-10 rounded-full flex items-center justify-center text-white/70 hover:text-white hover:bg-white/10 transition-colors disabled:opacity-30 disabled:cursor-not-allowed"
            aria-label="Next clip"
          >
            <SkipForward className="w-5 h-5" />
          </button>
        </div>

      </div>
    </div>
  )
}
