// ============================================================
// VidMind AI — Public Shared Knowledge Canvas Page
// pages/share/[token].tsx
//
// Read-only public knowledge canvas view accessible to anyone
// with the secret share link. Supports all 5 interactive visual formats.
// ============================================================

import React, { useState, useEffect, useCallback, useMemo } from 'react'
import { useRouter } from 'next/router'
import Head from 'next/head'
import Link from 'next/link'
import axios from 'axios'
import {
  Sparkles,
  GitFork,
  BookOpen,
  Network,
  Cpu,
  Clock,
  Lock,
  ArrowRight,
  ExternalLink,
} from 'lucide-react'
import { cn } from '@/utils/cn'
import { Spinner } from '@/components/ui/Spinner'
import {
  MindmapCanvas,
  BlueprintCanvas,
  ConceptMapCanvas,
  CheatsheetBoard,
  TimelineStream,
  SegmentFocusModal,
} from '@/components/canvas'
import type {
  KnowledgeFormatType,
  KnowledgeFormatPayload,
  KnowledgeNode,
  UserVideo,
  Video,
} from '@/types'

const FORMATS: Array<{
  id: KnowledgeFormatType
  label: string
  icon: React.ComponentType<{ className?: string }>
  desc: string
}> = [
  { id: 'mindmap', label: 'Mindmap', icon: GitFork, desc: 'Radial branch breakdown' },
  { id: 'cheatsheet', label: 'Cheatsheet', icon: BookOpen, desc: 'Quick takeaways & formulas' },
  { id: 'concept_map', label: 'Concept Map', icon: Network, desc: 'Interlinked topic graph' },
  { id: 'blueprint', label: 'Blueprint', icon: Cpu, desc: 'Step-by-step architecture' },
  { id: 'timeline', label: 'Timeline', icon: Clock, desc: 'Chronological progression' },
]

interface PublicCanvasData {
  share_token: string
  preferred_format?: string
  video: Video
}

export default function PublicSharedCanvasPage() {
  const router = useRouter()
  const { token, format: queryFormat } = router.query

  const activeFormat: KnowledgeFormatType = useMemo(() => {
    if (!queryFormat || typeof queryFormat !== 'string') return 'mindmap'
    const valid = ['mindmap', 'cheatsheet', 'concept_map', 'blueprint', 'timeline']
    return valid.includes(queryFormat) ? (queryFormat as KnowledgeFormatType) : 'mindmap'
  }, [queryFormat])

  const [publicData, setPublicData] = useState<PublicCanvasData | null>(null)
  const [payload, setPayload] = useState<KnowledgeFormatPayload | null>(null)
  const [formatCache, setFormatCache] = useState<Record<string, KnowledgeFormatPayload>>({})
  const [isLoading, setIsLoading] = useState(true)
  const [isFormatLoading, setIsFormatLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // Segment modal
  const [selectedNode, setSelectedNode] = useState<KnowledgeNode | null>(null)
  const [isModalOpen, setIsModalOpen] = useState(false)

  // Base API URL for unauthenticated public requests
  const rawApi = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000'
  const apiBase = rawApi.endsWith('/api') ? rawApi : `${rawApi}/api`

  // Fetch Public Video Info
  useEffect(() => {
    if (!token || typeof token !== 'string') return
    setIsLoading(true)
    setError(null)

    axios
      .get<PublicCanvasData>(`${apiBase}/videos/public/canvas/${token}/`)
      .then((res) => {
        setPublicData(res.data)
      })
      .catch((err) => {
        console.error('Failed to load public canvas metadata', err)
        setError('This canvas is private or does not exist.')
      })
      .finally(() => {
        setIsLoading(false)
      })
  }, [token, apiBase])

  // Fetch format data whenever format changes
  const fetchPublicFormat = useCallback(
    async (fmt: KnowledgeFormatType) => {
      if (!token || typeof token !== 'string') return

      if (formatCache[fmt]) {
        setPayload(formatCache[fmt])
        return
      }

      setIsFormatLoading(true)
      try {
        const res = await axios.get<KnowledgeFormatPayload>(
          `${apiBase}/videos/public/canvas/${token}/formats/${fmt}/`
        )
        setPayload(res.data)
        setFormatCache((prev) => ({ ...prev, [fmt]: res.data }))
      } catch (err) {
        console.error('Failed to load public format', err)
      } finally {
        setIsFormatLoading(false)
      }
    },
    [token, apiBase, formatCache]
  )

  useEffect(() => {
    if (publicData) {
      fetchPublicFormat(activeFormat)
    }
  }, [publicData, activeFormat, fetchPublicFormat])

  // Switch format
  const handleSwitchFormat = (newFmt: KnowledgeFormatType) => {
    if (newFmt === activeFormat) return
    if (formatCache[newFmt]) {
      setPayload(formatCache[newFmt])
    }
    router.replace(
      {
        pathname: router.pathname,
        query: { ...router.query, format: newFmt },
      },
      undefined,
      { shallow: true }
    )
  }

  // Construct mock UserVideo for renderer compatibility
  const userVideo: UserVideo | null = useMemo(() => {
    if (!publicData) return null
    return {
      id: publicData.share_token,
      user_id: 'public_guest',
      video: publicData.video,
      storage_type: 'reference' as any,
      file_url: null,
      processing_status: 'completed' as any,
      saved_at: new Date().toISOString(),
      last_accessed_at: null,
      is_public: true,
      share_token: publicData.share_token,
    }
  }, [publicData])

  const handleSelectNode = (node: KnowledgeNode) => {
    setSelectedNode(node)
    setIsModalOpen(true)
  }

  const nodes = payload?.nodes || []
  const currentNodeIndex = selectedNode
    ? nodes.findIndex((n) => n.id === selectedNode.id)
    : -1
  const hasPrev = currentNodeIndex > 0
  const hasNext = currentNodeIndex >= 0 && currentNodeIndex < nodes.length - 1

  const handlePrevSegment = () => {
    if (hasPrev) setSelectedNode(nodes[currentNodeIndex - 1])
  }

  const handleNextSegment = () => {
    if (hasNext) setSelectedNode(nodes[currentNodeIndex + 1])
  }

  // Error / Private Canvas Screen
  if (error && !isLoading) {
    return (
      <div className="flex flex-col items-center justify-center min-h-screen bg-[#FBFBFD] px-4 text-center">
        <Head>
          <title>Private Canvas — VidMind AI</title>
        </Head>
        <div className="w-14 h-14 rounded-2xl bg-slate-100 border border-slate-200 text-slate-500 flex items-center justify-center mb-4">
          <Lock className="w-7 h-7" />
        </div>
        <h1 className="text-xl font-bold text-slate-900 mb-2">This Canvas is Private</h1>
        <p className="text-sm text-slate-500 max-w-md mb-6 leading-relaxed">
          The creator of this knowledge map has not enabled public sharing, or the link has expired.
        </p>
        <div className="flex items-center gap-3">
          <Link
            href="/"
            className="px-4 py-2 rounded-xl text-xs font-semibold bg-white border border-slate-200 text-slate-700 hover:bg-slate-50 transition-colors shadow-xs"
          >
            Go to Homepage
          </Link>
          <Link
            href="/auth/login"
            className="px-4 py-2 rounded-xl text-xs font-semibold bg-indigo-600 text-white hover:bg-indigo-700 transition-colors shadow-xs"
          >
            Sign In to VidMind
          </Link>
        </div>
      </div>
    )
  }

  return (
    <div className="flex flex-col h-screen w-screen overflow-hidden bg-[#FBFBFD] text-slate-800">
      <Head>
        <title>
          {publicData?.video?.title
            ? `${publicData.video.title} — Shared Knowledge Canvas`
            : 'Shared Knowledge Canvas — VidMind AI'}
        </title>
      </Head>

      {/* ── Top Navigation Bar ── */}
      <header className="h-14 px-4 bg-white/95 backdrop-blur-md border-b border-slate-200/90 flex items-center justify-between shrink-0 z-30 shadow-xs">
        {/* Left: Brand + Video Title */}
        <div className="flex items-center gap-3 min-w-0">
          <Link
            href="/"
            className="flex items-center gap-2 group shrink-0"
            title="VidMind AI"
          >
            <div className="w-8 h-8 rounded-xl bg-gradient-to-tr from-indigo-600 to-purple-600 flex items-center justify-center shadow-md">
              <Sparkles className="w-4 h-4 text-white" />
            </div>
            <span className="text-sm font-bold bg-gradient-to-r from-slate-900 via-indigo-950 to-slate-800 bg-clip-text text-transparent hidden sm:inline">
              VidMind AI
            </span>
          </Link>

          <div className="h-4 w-px bg-slate-200 hidden sm:block" />

          <div className="min-w-0">
            <h1 className="text-xs sm:text-sm font-semibold text-slate-900 truncate max-w-[200px] sm:max-w-xs md:max-w-md">
              {publicData?.video?.title || 'Shared Knowledge Canvas'}
            </h1>
            <p className="text-[10px] text-slate-500 truncate">
              {publicData?.video?.channel_name || 'YouTube Video Map'}
            </p>
          </div>
        </div>

        {/* Center: Format Switcher Pills */}
        <div className="hidden lg:flex items-center gap-1 p-1 rounded-xl bg-slate-100/90 border border-slate-200 shadow-inner">
          {FORMATS.map((fmt) => {
            const Icon = fmt.icon
            const isActive = activeFormat === fmt.id
            return (
              <button
                key={fmt.id}
                onClick={() => handleSwitchFormat(fmt.id)}
                className={cn(
                  'flex items-center gap-1.5 px-3 py-1 rounded-lg text-xs font-semibold transition-all',
                  isActive
                    ? 'bg-white text-slate-900 shadow-xs border border-slate-200/90'
                    : 'text-slate-600 hover:text-slate-900 hover:bg-white/60'
                )}
              >
                <Icon
                  className={cn(
                    'w-3.5 h-3.5',
                    isActive ? 'text-indigo-600' : 'text-slate-500'
                  )}
                />
                <span>{fmt.label}</span>
              </button>
            )
          })}
        </div>

        {/* Right: CTA to create your own */}
        <div className="flex items-center gap-2">
          {/* Mobile format dropdown */}
          <div className="lg:hidden flex items-center">
            <select
              value={activeFormat}
              onChange={(e) => handleSwitchFormat(e.target.value as KnowledgeFormatType)}
              className="bg-white border border-slate-200 text-slate-800 text-xs rounded-lg px-2 py-1.5 focus:outline-none"
            >
              {FORMATS.map((f) => (
                <option key={f.id} value={f.id}>
                  {f.label}
                </option>
              ))}
            </select>
          </div>

          <Link
            href="/auth/register"
            className="flex items-center gap-1.5 px-3.5 py-1.5 rounded-xl text-xs font-semibold bg-gradient-to-r from-indigo-600 to-purple-600 text-white hover:from-indigo-700 hover:to-purple-700 shadow-xs transition-all active:scale-95"
          >
            <span>Try VidMind Free</span>
            <ArrowRight className="w-3.5 h-3.5" />
          </Link>
        </div>
      </header>

      {/* ── Main Canvas Viewport ── */}
      <main className="flex-1 relative overflow-hidden bg-[#FBFBFD]">
        {/* Loading state */}
        {(isLoading || isFormatLoading) && !payload && (
          <div className="absolute inset-0 z-40 bg-white/90 backdrop-blur-md flex flex-col items-center justify-center gap-4">
            <div className="w-14 h-14 rounded-2xl bg-gradient-to-tr from-indigo-600 to-purple-600 flex items-center justify-center shadow-xl animate-pulse">
              <Sparkles className="w-7 h-7 text-white" />
            </div>
            <div className="text-center">
              <h3 className="text-sm font-bold text-slate-800">
                Loading Shared Canvas...
              </h3>
              <p className="text-xs text-slate-500 mt-1">
                Rendering interactive knowledge diagram.
              </p>
            </div>
            <Spinner className="w-5 h-5 text-indigo-600 mt-2" />
          </div>
        )}

        {/* Active Visual Format Renderer */}
        {payload && userVideo && (
          <>
            {activeFormat === 'mindmap' && (
              <MindmapCanvas
                payload={payload}
                userVideo={userVideo}
                onSelectNode={handleSelectNode}
                selectedNodeId={selectedNode?.id}
              />
            )}
            {activeFormat === 'cheatsheet' && (
              <CheatsheetBoard
                payload={payload}
                userVideo={userVideo}
                onSelectNode={handleSelectNode}
                selectedNodeId={selectedNode?.id}
              />
            )}
            {activeFormat === 'concept_map' && (
              <ConceptMapCanvas
                payload={payload}
                userVideo={userVideo}
                onSelectNode={handleSelectNode}
                selectedNodeId={selectedNode?.id}
              />
            )}
            {activeFormat === 'blueprint' && (
              <BlueprintCanvas
                payload={payload}
                userVideo={userVideo}
                onSelectNode={handleSelectNode}
                selectedNodeId={selectedNode?.id}
              />
            )}
            {activeFormat === 'timeline' && (
              <TimelineStream
                payload={payload}
                userVideo={userVideo}
                onSelectNode={handleSelectNode}
                selectedNodeId={selectedNode?.id}
              />
            )}
          </>
        )}
      </main>

      {/* ── Segment Interaction Focus Modal ── */}
      {selectedNode && userVideo && (
        <SegmentFocusModal
          node={selectedNode}
          userVideo={userVideo}
          isOpen={isModalOpen}
          onClose={() => setIsModalOpen(false)}
          onPrevSegment={handlePrevSegment}
          onNextSegment={handleNextSegment}
          hasPrev={hasPrev}
          hasNext={hasNext}
        />
      )}
    </div>
  )
}
