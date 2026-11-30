// ============================================================
// VidMind AI — ChatWindow Component
// src/components/chat/ChatWindow.tsx
//
// Main chat interface for a single session.
// Shows message list, attached video chips, input bar,
// collapsible Summary & Topics drawer, and "add video" button.
// ============================================================

import React, {
  useRef,
  useEffect,
  useState,
  useCallback,
} from 'react'
import {
  Send,
  Plus,
  X,
  Video,
  Lock,
  Sparkles,
  FileText,
  Play,
  MessageSquare,
  ChevronDown,
  ChevronUp,
  Clock,
  ArrowRight,
  ExternalLink,
} from 'lucide-react'
import { cn }                    from '@/utils/cn'
import { MessageBubble, TypingIndicator } from './MessageBubble'
import { IconButton }            from '@components/ui/Button'
import { EmptyState, EmptyIcons } from '@components/ui'
import { useToast }              from '@/components/ui/Toast'
import { formatDuration }        from '@/components/video/VideoCard'
import { getStarterPillsForScope, detectVideoType, StarterPill } from '../../utils/videoType'
import type { ChatSession, ChatMessage, User, UserVideo } from '@/types'

// ------------------------------------------------------------
// STARTER PROMPTS
// ------------------------------------------------------------

const STARTER_PROMPTS = [
  'Summarize key takeaways',
  'Explain the main topic in simple terms',
  'What are the key action points or lessons?',
  'Break down the highlighted topics in detail',
]

// ------------------------------------------------------------
// VIDEO OVERVIEW CONTENT (reusable in Starter & Drawer)
// ------------------------------------------------------------

export interface VideoOverviewContentProps {
  userVideo: UserVideo
  onSeek?: (seconds: number, targetVideoId?: string) => void
  onSelectPrompt?: (prompt: string) => void
  isDrawer?: boolean
  activeScope?: 'all' | string
}

export const VideoOverviewContent: React.FC<VideoOverviewContentProps> = ({
  userVideo,
  onSeek,
  onSelectPrompt,
  isDrawer = false,
  activeScope = 'all',
}) => {
  const video = userVideo.video
  const cuts = userVideo.cuts ?? []
  const summaryText =
    video?.description ||
    'Video analysis and overview ready. Ask anything about this video to begin.'
  const [isExpandedSummary, setIsExpandedSummary] = useState(false)
  const pills: StarterPill[] = getStarterPillsForScope(activeScope, userVideo)
  const archetype = detectVideoType(userVideo)

  return (
    <div className={cn('flex flex-col gap-4 w-full', !isDrawer && 'max-w-2xl mx-auto py-2')}>
      {/* Video Overview Card */}
      <div className="bg-[var(--color-bg-secondary)] border border-[var(--color-border-secondary)] rounded-2xl p-4 shadow-2xs overflow-hidden flex flex-col gap-3.5">
        
        {/* Header with thumbnail and metadata */}
        <div className="flex items-start gap-3.5">
          <div className="relative w-28 h-18 sm:w-36 sm:h-22 rounded-lg bg-[var(--color-bg-tertiary)] overflow-hidden shrink-0 border border-[var(--color-border-tertiary)] group">
            {video?.thumbnail_url ? (
              <img
                src={video.thumbnail_url}
                alt={video.title || 'Video thumbnail'}
                className="w-full h-full object-cover"
                loading="lazy"
              />
            ) : (
              <div className="w-full h-full flex items-center justify-center">
                <Video className="w-6 h-6 text-[var(--color-text-tertiary)]" />
              </div>
            )}
            {video?.duration_seconds ? (
              <span className="absolute bottom-1 right-1 bg-black/75 backdrop-blur-xs text-white text-[10px] font-medium px-1.5 py-0.5 rounded">
                {formatDuration(video.duration_seconds)}
              </span>
            ) : null}
          </div>

          <div className="flex-1 min-w-0 flex flex-col justify-center">
            <div className="inline-flex items-center gap-1.5 text-caption font-semibold text-primary-600 mb-1">
              <Sparkles className="w-3.5 h-3.5" />
              <span>Video Overview</span>
            </div>
            <h3 className="text-body-sm sm:text-body font-semibold text-[var(--color-text-primary)] line-clamp-2 leading-snug">
              {video?.title || 'Video Title'}
            </h3>
            <div className="text-caption text-[var(--color-text-tertiary)] mt-1 flex items-center gap-1.5 flex-wrap">
              <span className="truncate max-w-[140px]">{video?.channel_name || 'Channel'}</span>
              {video?.duration_seconds ? (
                <>
                  <span>•</span>
                  <span className="shrink-0">{formatDuration(video.duration_seconds)}</span>
                </>
              ) : null}
            </div>
            {userVideo.id && !userVideo.id.startsWith('uv_') && (
              <a
                href={`/workspace/${userVideo.id}`}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1 text-[11px] font-medium text-primary-600 hover:text-primary-700 mt-1.5 hover:underline w-fit"
              >
                <span>Open in Workspace</span>
                <ExternalLink className="w-3 h-3" />
              </a>
            )}
          </div>
        </div>

        {/* Summary Description */}
        <div className="bg-[var(--color-bg-primary)] border border-[var(--color-border-tertiary)] rounded-xl p-3.5 text-body-sm text-[var(--color-text-secondary)] leading-relaxed">
          <div className="flex items-center gap-2 mb-1.5 text-caption font-medium text-[var(--color-text-primary)]">
            <FileText className="w-3.5 h-3.5 text-primary-500" />
            <span>Summary & Details</span>
          </div>
          <p className={cn('text-body-sm text-[var(--color-text-secondary)]', !isExpandedSummary && 'line-clamp-3')}>
            {summaryText}
          </p>
          {summaryText.length > 200 && (
            <button
              type="button"
              onClick={() => setIsExpandedSummary(!isExpandedSummary)}
              className="mt-1.5 text-caption font-medium text-primary-600 hover:text-primary-700 inline-flex items-center gap-1"
            >
              {isExpandedSummary ? (
                <>Show less <ChevronUp className="w-3 h-3" /></>
              ) : (
                <>Read more <ChevronDown className="w-3 h-3" /></>
              )}
            </button>
          )}
        </div>

        {/* Highlighted Topics / Cuts */}
        {cuts.length > 0 && (
          <div className="flex flex-col gap-2 pt-1">
            <div className="flex items-center justify-between">
              <span className="text-caption font-semibold text-[var(--color-text-primary)] uppercase tracking-wider">
                Highlighted Topics ({cuts.length})
              </span>
              <span className="text-[11px] text-[var(--color-text-tertiary)]">
                Click any topic to discuss with AI
              </span>
            </div>

            <div className={cn(
              'grid gap-2 overflow-y-auto pr-1',
              isDrawer ? 'grid-cols-1 max-h-72' : 'grid-cols-1 sm:grid-cols-2 max-h-60'
            )}>
              {cuts.map((cut) => {
                const title = cut.title || `Segment ${cut.cut_order + 1}`
                return (
                  <div
                    key={cut.id || cut.cut_order}
                    onClick={() => {
                      const prompt = `Please provide a detailed explanation and breakdown of the topic "${title}" from this video.${cut.ai_rationale ? ` Context: ${cut.ai_rationale}` : ''}`
                      onSelectPrompt?.(prompt)
                    }}
                    role="button"
                    tabIndex={0}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault()
                        const prompt = `Please provide a detailed explanation and breakdown of the topic "${title}" from this video.${cut.ai_rationale ? ` Context: ${cut.ai_rationale}` : ''}`
                        onSelectPrompt?.(prompt)
                      }
                    }}
                    className={cn(
                      'group/card flex items-start gap-2.5 p-2.5 rounded-xl text-left cursor-pointer transition-all',
                      'bg-[var(--color-bg-primary)] border border-[var(--color-border-tertiary)]',
                      'hover:border-primary-400 hover:bg-primary-50/40 hover:shadow-xs active:scale-[0.99]',
                    )}
                    title={`Click to discuss "${title}" with AI`}
                  >
                    {/* Timestamp button */}
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation()
                        onSeek?.(cut.start_seconds)
                      }}
                      className={cn(
                        'shrink-0 inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[11px] font-mono font-medium',
                        'bg-primary-50 text-primary-700 border border-primary-200 hover:bg-primary-100 hover:border-primary-300 transition-colors',
                      )}
                      title={`Seek / jump to ${formatDuration(cut.start_seconds)}`}
                    >
                      <Play className="w-2.5 h-2.5 fill-current" />
                      <span>{formatDuration(cut.start_seconds)}</span>
                    </button>

                    {/* Topic details */}
                    <div className="flex-1 min-w-0">
                      <div className="flex items-center justify-between gap-1.5">
                        <p className="text-caption font-semibold text-[var(--color-text-primary)] truncate group-hover/card:text-primary-700 transition-colors">
                          {title}
                        </p>
                        <span className="opacity-0 group-hover/card:opacity-100 transition-opacity text-[10px] font-semibold text-primary-600 shrink-0 inline-flex items-center gap-0.5">
                          Discuss <ArrowRight className="w-2.5 h-2.5" />
                        </span>
                      </div>
                      {cut.ai_rationale && (
                        <p className="text-[11px] text-[var(--color-text-tertiary)] line-clamp-2 mt-0.5 leading-snug">
                          {cut.ai_rationale}
                        </p>
                      )}
                    </div>
                  </div>
                )
              })}
            </div>
          </div>
        )}
      </div>

      {/* Discussion Call to Action & Dynamic Starter Prompts */}
      <div className="bg-primary-50/70 border border-primary-100 rounded-2xl p-4 flex flex-col gap-3">
        <div className="flex items-center gap-2.5">
          <div className="w-8 h-8 rounded-lg bg-primary-100 flex items-center justify-center text-primary-600 shrink-0">
            <MessageSquare className="w-4 h-4" />
          </div>
          <div>
            <h4 className="text-body-sm font-semibold text-primary-950 flex items-center gap-2">
              <span>{activeScope === 'all' ? 'Compare Across Videos' : `Explore ${video?.title ? `"${video.title.slice(0, 30)}…"` : 'Video'}`}</span>
              <span className="px-1.5 py-0.5 rounded text-[10px] font-semibold uppercase bg-primary-100 text-primary-800">
                {activeScope === 'all' ? 'Comparative' : archetype}
              </span>
            </h4>
            <p className="text-caption text-primary-700">
              {activeScope === 'all'
                ? 'Select a comparative prompt or ask a question comparing concepts:'
                : 'Click a topic above or select a tailored question below:'}
            </p>
          </div>
        </div>

        <div className="flex flex-wrap gap-2 pt-1">
          {pills.map((pill) => (
            <button
              key={pill.label}
              type="button"
              onClick={() => onSelectPrompt?.(pill.prompt)}
              className={cn(
                'inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full text-caption font-medium text-left',
                'bg-white border border-primary-200 text-primary-900 shadow-2xs hover:bg-primary-50 hover:border-primary-400 active:scale-[0.98] transition-all',
              )}
              title={pill.prompt}
            >
              <Sparkles className="w-3 h-3 text-primary-500 shrink-0" />
              <span>{pill.label}</span>
            </button>
          ))}
        </div>
      </div>
    </div>
  )
}

// ------------------------------------------------------------
// VIDEO CHIP — shows an attached video in the session header
// ------------------------------------------------------------

const VideoChip: React.FC<{
  userVideo:  UserVideo
  onRemove?:  () => void
  onClick?:   () => void
}> = ({ userVideo, onRemove, onClick }) => (
  <div className={cn(
    'inline-flex items-center gap-1.5 px-2.5 py-1 min-w-0',
    'bg-primary-50 border border-primary-100',
    'rounded-full text-caption font-medium text-primary-800',
    'max-w-full sm:max-w-[190px]',
  )}>
    <button
      type="button"
      onClick={onClick}
      className="inline-flex items-center gap-1.5 min-w-0 truncate hover:text-primary-950 transition-colors text-left"
      title={`Click to view summary & topics for ${userVideo.video.title}`}
    >
      <Video className="w-3 h-3 shrink-0" aria-hidden="true" />
      <span className="truncate">{userVideo.video.title}</span>
    </button>
    {onRemove && (
      <button
        type="button"
        onClick={onRemove}
        aria-label={`Remove ${userVideo.video.title}`}
        className="shrink-0 hover:text-primary-900 transition-colors ml-0.5"
      >
        <X className="w-3 h-3" />
      </button>
    )}
  </div>
)

// ------------------------------------------------------------
// TYPES
// ------------------------------------------------------------

export interface ChatWindowProps {
  session?:       ChatSession | null
  currentUser?:   User | null
  isLoading?:     boolean
  isTyping?:      boolean
  compact?:       boolean
  onSendMessage?: (content: string, focusVideoId?: string | null) => void
  onAddVideo?:    () => void
  onUpgradeRequired?: () => void
  onRemoveVideo?: (userVideoId: string) => void
  onSeek?:        (seconds: number, targetVideoId?: string) => void
  className?:     string
}

// ------------------------------------------------------------
// COMPONENT
// ------------------------------------------------------------

const ChatWindow: React.FC<ChatWindowProps> = ({
  session,
  currentUser,
  isLoading   = false,
  isTyping    = false,
  compact     = false,
  onSendMessage,
  onAddVideo,
  onUpgradeRequired,
  onRemoveVideo,
  onSeek,
  className,
}) => {
  const { toast } = useToast()
  const [input,      setInput]      = useState('')
  const [showDrawer, setShowDrawer] = useState(false)
  const [selectedVideoIdx, setSelectedVideoIdx] = useState(0)
  const [activeScope, setActiveScope] = useState<'all' | string>('all')
  const messagesRef                 = useRef<HTMLDivElement>(null)
  const inputRef                    = useRef<HTMLTextAreaElement>(null)

  const messages  = session?.messages ?? []
  const videos    = session?.videos   ?? []
  const canSend   = input.trim().length > 0 && !isLoading

  const currentVideo = videos[selectedVideoIdx] || videos[0]
  const totalCutsCount = videos.reduce((acc, v) => acc + (v.cuts?.length ?? 0), 0)

  // Auto-sync scope when videos change
  useEffect(() => {
    if (videos.length === 1) {
      setActiveScope(videos[0].id)
      setSelectedVideoIdx(0)
    } else if (videos.length > 1 && activeScope !== 'all' && !videos.some((v) => v.id === activeScope)) {
      setActiveScope('all')
    }
  }, [videos, activeScope])

  // Auto-scroll to bottom on new messages
  useEffect(() => {
    const el = messagesRef.current
    if (el) el.scrollTop = el.scrollHeight
  }, [session?.messages, isTyping])

  const handleSend = useCallback(() => {
    const trimmed = input.trim()
    if (!trimmed) return
    const focusId = activeScope === 'all' ? null : activeScope
    onSendMessage?.(trimmed, focusId)
    setInput('')
    inputRef.current?.focus()
  }, [input, activeScope, onSendMessage])

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    // Send on Enter (without Shift)
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      handleSend()
    }
  }

  const isPremiumOrStaff = Boolean(
    currentUser?.subscription_tier === 'premium' ||
    (currentUser as any)?.is_staff ||
    (currentUser as any)?.is_superuser ||
    (currentUser as any)?.subscription?.plan?.name?.toLowerCase() === 'premium'
  )

  const handleAddVideoClick = () => {
    if (videos.length >= 1 && !isPremiumOrStaff) {
      if (onUpgradeRequired) {
        onUpgradeRequired()
      } else {
        toast.error('Multi-video chat sessions require a Premium subscription. Please upgrade to Premium.')
      }
      return
    }
    onAddVideo?.()
  }

  const handleSeekVideo = useCallback((seconds: number) => {
    const targetVideoId = activeScope === 'all' ? currentVideo?.id : activeScope
    onSeek?.(seconds, targetVideoId)
  }, [activeScope, currentVideo, onSeek])

  const inputPlaceholder =
    videos.length > 1
      ? activeScope === 'all'
        ? 'Ask across these videos…'
        : `Ask about "${currentVideo?.video?.title?.slice(0, 28) || 'focused video'}"…`
      : 'Ask something about this video…'

  const showAddLocked = videos.length >= 1 && !isPremiumOrStaff

  return (
    <div className={cn('relative flex flex-col h-full overflow-hidden', className)}>

      {/* ── Session header ── */}
      <div className={cn(
        'shrink-0 border-b border-[var(--color-border-tertiary)] bg-[var(--color-bg-primary)]',
        'flex items-center justify-between gap-2 z-10',
        compact ? 'px-2.5 py-2 gap-1.5' : 'px-3 sm:px-4 py-2 sm:py-2.5',
      )}>
        {/* Attached video summary (compact / mobile multi-video) + horizontal chips on single-video or wide view */}
        <div className="flex items-center gap-1.5 flex-1 min-w-0">
          {videos.length > 1 ? (
            <>
              <button
                type="button"
                onClick={() => setShowDrawer((v) => !v)}
                className={cn(
                  'inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-caption font-semibold max-w-full min-w-0',
                  'bg-primary-50 border border-primary-100 text-primary-800 hover:bg-primary-100/70 transition-colors',
                  compact ? 'inline-flex' : 'inline-flex sm:hidden',
                )}
                title="Inspect attached videos & summaries"
              >
                <Video className="w-3 h-3 shrink-0" aria-hidden="true" />
                <span className="truncate">{videos.length} videos</span>
              </button>
              {!compact && (
                <div className="hidden sm:flex items-center gap-2 flex-nowrap">
                  {videos.map((uv, idx) => (
                    <VideoChip
                      key={uv.id}
                      userVideo={uv}
                      onClick={() => {
                        setSelectedVideoIdx(idx)
                        setShowDrawer((prev) => (selectedVideoIdx === idx ? !prev : true))
                      }}
                      onRemove={onRemoveVideo ? () => onRemoveVideo(uv.id) : undefined}
                    />
                  ))}
                </div>
              )}
            </>
          ) : videos.length === 1 ? (
            <VideoChip
              userVideo={videos[0]}
              onClick={() => {
                setSelectedVideoIdx(0)
                setShowDrawer((prev) => !prev)
              }}
            />
          ) : (
            <p className="text-caption text-[var(--color-text-tertiary)] truncate">
              No videos attached
            </p>
          )}
        </div>

        {/* Action buttons */}
        <div className="flex items-center gap-1.5 shrink-0">
          {videos.length > 0 && (
            <button
              type="button"
              onClick={() => setShowDrawer((v) => !v)}
              className={cn(
                'shrink-0 flex items-center gap-1',
                compact ? 'px-2 py-1 min-h-[30px]' : 'px-2.5 py-1.5 min-h-[32px]',
                'text-caption font-medium rounded-lg border transition-colors',
                showDrawer
                  ? 'bg-primary-50 text-primary-700 border-primary-300'
                  : 'text-[var(--color-text-secondary)] border-[var(--color-border-secondary)] hover:bg-[var(--color-bg-secondary)] hover:text-[var(--color-text-primary)]',
              )}
              title="View video summary and pick topics anytime"
            >
              <Sparkles className="w-3.5 h-3.5 text-primary-500 shrink-0" />
              <span className={compact ? 'hidden' : 'hidden sm:inline'}>Summary & Topics</span>
              <span className={compact ? 'inline' : 'sm:hidden'}>Topics</span>
              {totalCutsCount > 0 && (
                <span className="px-1.5 py-0.2 rounded-full text-[10px] font-bold bg-primary-100 text-primary-800">
                  {totalCutsCount}
                </span>
              )}
            </button>
          )}

          {/* Add video button */}
          {onAddVideo && (
            <button
              type="button"
              onClick={handleAddVideoClick}
              title={showAddLocked ? 'Multi-video chat requires a Premium subscription' : 'Add another video to this chat'}
              className={cn(
                'shrink-0 flex items-center gap-1',
                compact ? 'px-2 py-1 min-h-[30px]' : 'px-2.5 py-1.5 min-h-[32px]',
                'text-caption font-medium rounded-lg border border-[var(--color-border-secondary)]',
                showAddLocked
                  ? 'opacity-75 bg-[var(--color-bg-secondary)] text-[var(--color-text-tertiary)] cursor-pointer'
                  : 'text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-secondary)] hover:text-[var(--color-text-primary)]',
                'transition-colors duration-fast',
                'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary-200',
              )}
            >
              {showAddLocked ? (
                <Lock className="w-3 h-3 text-[var(--color-text-tertiary)]" aria-hidden="true" />
              ) : (
                <Plus className="w-3.5 h-3.5" aria-hidden="true" />
              )}
              <span>{compact ? 'Add' : 'Add video'}</span>
            </button>
          )}
        </div>
      </div>

      {/* ── Active Scope Selector Strip (when multiple videos attached) ── */}
      {videos.length > 1 && (
        <div className={cn(
          'shrink-0 flex items-center gap-1.5 py-1.5 border-b border-[var(--color-border-tertiary)] bg-[var(--color-bg-secondary)] overflow-x-auto scrollbar-none z-10',
          compact ? 'px-3' : 'px-3 sm:px-4',
        )}>
          <span className="text-[10px] font-semibold text-[var(--color-text-tertiary)] uppercase tracking-wider shrink-0 mr-0.5">
            Focus:
          </span>
          <button
            type="button"
            onClick={() => setActiveScope('all')}
            className={cn(
              'inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-caption font-semibold transition-all shrink-0',
              activeScope === 'all'
                ? 'bg-primary-600 text-white shadow-2xs'
                : 'bg-[var(--color-bg-tertiary)] text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-secondary)] hover:text-[var(--color-text-primary)] border border-[var(--color-border-tertiary)]'
            )}
          >
            <span>🌐 All</span>
            <span
              className={cn(
                'px-1.5 py-0.2 rounded-full text-[10px]',
                activeScope === 'all'
                  ? 'bg-primary-700/60 text-white'
                  : 'bg-[var(--color-bg-secondary)] text-[var(--color-text-tertiary)]'
              )}
            >
              {videos.length}
            </span>
          </button>

          {videos.map((uv, idx) => {
            const isActive = activeScope === uv.id
            return (
              <div
                key={uv.id}
                className={cn(
                  'inline-flex items-center gap-1 rounded-full transition-all shrink-0 max-w-[180px]',
                  isActive
                    ? 'bg-primary-50 text-primary-800 border border-primary-500 font-semibold shadow-2xs dark:bg-primary-950/40 dark:text-primary-300'
                    : 'bg-[var(--color-bg-primary)] text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-tertiary)] border border-[var(--color-border-tertiary)]'
                )}
              >
                <button
                  type="button"
                  onClick={() => {
                    setActiveScope(uv.id)
                    setSelectedVideoIdx(idx)
                  }}
                  className="inline-flex items-center gap-1.5 pl-2.5 pr-2 py-1 text-caption font-medium min-w-0 truncate"
                  title={`Focus specifically on: ${uv.video.title}`}
                >
                  <Video className="w-3 h-3 shrink-0" />
                  <span className="truncate">{uv.video.title}</span>
                </button>
                {onRemoveVideo && (
                  <button
                    type="button"
                    onClick={() => onRemoveVideo(uv.id)}
                    aria-label={`Remove ${uv.video.title}`}
                    title={`Remove ${uv.video.title} from chat`}
                    className="pr-2 py-1 text-[var(--color-text-tertiary)] hover:text-red-500 transition-colors shrink-0"
                  >
                    <X className="w-3 h-3" />
                  </button>
                )}
              </div>
            )
          })}
        </div>
      )}

      {/* ── Slide-over drawer: Summary & Topics (accessible anytime) ── */}
      {showDrawer && currentVideo && (
        <div className="absolute inset-y-0 right-0 z-30 w-full sm:w-[420px] bg-[var(--color-bg-primary)] border-l border-[var(--color-border-tertiary)] shadow-2xl flex flex-col animate-in slide-in-from-right duration-200">
          <div className="flex items-center justify-between px-4 py-3 border-b border-[var(--color-border-tertiary)] shrink-0 bg-[var(--color-bg-secondary)]">
            <div className="flex items-center gap-2">
              <Sparkles className="w-4 h-4 text-primary-600" />
              <span className="text-body-sm font-semibold text-[var(--color-text-primary)]">
                Video Summary & Topics
              </span>
            </div>
            <button
              type="button"
              onClick={() => setShowDrawer(false)}
              className="w-7 h-7 rounded-lg flex items-center justify-center text-[var(--color-text-tertiary)] hover:bg-[var(--color-bg-tertiary)] hover:text-[var(--color-text-primary)] transition-colors"
              aria-label="Close panel"
            >
              <X className="w-4 h-4" />
            </button>
          </div>

          {/* If multiple videos, switch tab */}
          {videos.length > 1 && (
            <div className="flex gap-1.5 px-4 py-2 border-b border-[var(--color-border-tertiary)] overflow-x-auto shrink-0 bg-[var(--color-bg-secondary)]">
              {videos.map((v, idx) => (
                <button
                  key={v.id}
                  type="button"
                  onClick={() => setSelectedVideoIdx(idx)}
                  className={cn(
                    'px-2.5 py-1 rounded-md text-caption truncate max-w-[150px] transition-colors',
                    selectedVideoIdx === idx
                      ? 'bg-primary-600 text-white font-medium'
                      : 'text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-tertiary)]'
                  )}
                >
                  {v.video.title}
                </button>
              ))}
            </div>
          )}

          <div className="flex-1 overflow-y-auto p-4">
            <VideoOverviewContent
              userVideo={currentVideo}
              onSeek={handleSeekVideo}
              activeScope={activeScope}
              onSelectPrompt={(p) => {
                const focusId = activeScope === 'all' ? null : activeScope
                onSendMessage?.(p, focusId)
                if (typeof window !== 'undefined' && window.innerWidth < 640) {
                  setShowDrawer(false)
                }
              }}
              isDrawer
            />
          </div>
        </div>
      )}

      {/* ── Messages ── */}
      <div
        ref={messagesRef}
        role="log"
        aria-label="Chat messages"
        aria-live="polite"
        className={cn(
          'flex-1 min-h-0 overflow-y-auto overscroll-contain flex flex-col',
          compact ? 'px-3 py-3 gap-3' : 'px-3 sm:px-4 py-3 sm:py-4 gap-4',
        )}
      >
        {messages.length === 0 && !isLoading ? (
          videos.length > 0 ? (
            <VideoOverviewContent
              userVideo={currentVideo}
              onSeek={handleSeekVideo}
              activeScope={activeScope}
              onSelectPrompt={(p) => {
                const focusId = activeScope === 'all' ? null : activeScope
                onSendMessage?.(p, focusId)
              }}
            />
          ) : (
            <EmptyState
              icon={EmptyIcons.chat}
              title="Start the conversation"
              description="Attach a video from your library or paste a YouTube URL to explore topics and chat."
              minHeight="200px"
            />
          )
        ) : (
          <>
            {messages.map((msg) => (
              <MessageBubble
                key={msg.id}
                message={msg}
                user={currentUser}
                compact={compact}
                onSeek={handleSeekVideo}
              />
            ))}
            {messages.length === 1 && messages[0].role === 'assistant' && (
              <div className="flex flex-col gap-2 pt-1 pb-2">
                <p className="text-caption font-medium text-[var(--color-text-secondary)] flex items-center gap-1.5">
                  <Sparkles className="w-3.5 h-3.5 text-primary-500" />
                  Suggested questions:
                </p>
                <div className="flex flex-wrap gap-2">
                  {getStarterPillsForScope(activeScope, currentVideo).map((pill: StarterPill) => (
                    <button
                      key={pill.label}
                      type="button"
                      onClick={() => {
                        const focusId = activeScope === 'all' ? null : activeScope
                        onSendMessage?.(pill.prompt, focusId)
                      }}
                      className={cn(
                        'inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full text-caption font-medium text-left',
                        'bg-[var(--color-bg-primary)] border border-[var(--color-border-secondary)] text-[var(--color-text-secondary)]',
                        'hover:text-primary-600 hover:border-primary-300 hover:bg-primary-50/50 active:scale-[0.98] transition-all',
                      )}
                      title={pill.prompt}
                    >
                      <span>{pill.label}</span>
                    </button>
                  ))}
                </div>
              </div>
            )}
            {isTyping && <TypingIndicator compact={compact} />}
          </>
        )}
      </div>

      {/* ── Input area ── */}
      <div className={cn(
        'shrink-0 border-t border-[var(--color-border-tertiary)] bg-[var(--color-bg-primary)]',
        compact ? 'px-3 py-2.5' : 'px-3 sm:px-4 py-2.5 sm:py-3',
        'pb-[max(0.625rem,env(safe-area-inset-bottom))]',
      )}>
        <div className={cn(
          'flex items-end gap-2',
          'bg-[var(--color-bg-secondary)]',
          'border border-[var(--color-border-secondary)]',
          'rounded-xl px-3 py-2',
          'focus-within:border-primary-400',
          'focus-within:ring-2 focus-within:ring-primary-200',
          'transition-colors duration-fast',
        )}>
          <textarea
            ref={inputRef}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={handleKeyDown}
            placeholder={inputPlaceholder}
            enterKeyHint="send"
            rows={1}
            disabled={isLoading}
            aria-label="Message input"
            className={cn(
              'flex-1 bg-transparent border-none outline-none resize-none',
              'text-base sm:text-body-sm leading-snug text-[var(--color-text-primary)]',
              'placeholder:text-[var(--color-text-tertiary)]',
              'max-h-32 overflow-y-auto',
              'disabled:opacity-50 disabled:cursor-not-allowed',
            )}
            style={{ fieldSizing: 'content' } as React.CSSProperties}
          />

          <IconButton
            aria-label="Send message"
            icon={<Send />}
            variant="primary"
            size="sm"
            disabled={!canSend}
            onClick={handleSend}
            className="shrink-0 mb-0.5 w-9 h-9 sm:w-8 sm:h-8"
          />
        </div>

        <p className="hidden sm:block text-caption text-[var(--color-text-tertiary)] mt-1.5 px-1 truncate">
          {compact ? 'Enter to send · Shift+Enter for new line' : 'Press Enter to send · Shift+Enter for new line'}
        </p>
      </div>
    </div>
  )
}

ChatWindow.displayName = 'ChatWindow'
export default ChatWindow
