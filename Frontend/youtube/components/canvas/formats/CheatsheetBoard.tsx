// ============================================================
// VidMind AI — Cheatsheet Board Component (Polished)
// components/canvas/formats/CheatsheetBoard.tsx
//
// High-density executive reference board:
//   • Clean light editorial theme matching modern study & reference guides
//   • Bento grid of actionable takeaways, instant copyable rules/formulas
//   • Semantic node-type filter chips (Rules, Stats, Steps, Warnings, Quotes)
//   • Collapsible category group accordions with Quick-Jump anchor bar
//   • 1-Click Markdown Copy & Direct File Download
// ============================================================

import React, { useState, useMemo, useCallback } from 'react'
import {
  BookOpen,
  Sparkles,
  Copy,
  Check,
  Play,
  Clock,
  Search,
  ChevronRight,
  ChevronDown,
  Layers,
  Download,
  FileDown,
} from 'lucide-react'
import { cn } from '@/utils/cn'
import { useToast } from '@/components/ui/Toast'
import { useGroupedNodes } from '@/hooks/useGroupedNodes'
import type { KnowledgeFormatPayload, KnowledgeNode, KnowledgeNodeType, UserVideo } from '@/types'

export interface CheatsheetBoardProps {
  payload: KnowledgeFormatPayload
  userVideo: UserVideo
  onSelectNode: (node: KnowledgeNode) => void
  selectedNodeId?: string | null
  className?: string
}

function formatTime(seconds: number): string {
  if (isNaN(seconds) || seconds < 0) return '00:00'
  const totalSeconds = Math.floor(seconds)
  const h = Math.floor(totalSeconds / 3600)
  const m = Math.floor((totalSeconds % 3600) / 60)
  const s = totalSeconds % 60
  if (h > 0) {
    return `${h}:${m < 10 ? '0' : ''}${m}:${s < 10 ? '0' : ''}${s}`
  }
  return `${m}:${s < 10 ? '0' : ''}${s}`
}

function getNodeTypeBadgeClasses(type?: string): string {
  switch (type?.toLowerCase()) {
    case 'step':
      return 'bg-emerald-50 text-emerald-700 border-emerald-200'
    case 'stat':
      return 'bg-cyan-50 text-cyan-700 border-cyan-200'
    case 'warning':
      return 'bg-amber-50 text-amber-700 border-amber-200'
    case 'definition':
      return 'bg-purple-50 text-purple-700 border-purple-200'
    case 'quote':
      return 'bg-fuchsia-50 text-fuchsia-700 border-fuchsia-200'
    case 'analogy':
      return 'bg-violet-50 text-violet-700 border-violet-200'
    case 'example':
      return 'bg-sky-50 text-sky-700 border-sky-200'
    case 'claim':
    default:
      return 'bg-indigo-50 text-indigo-700 border-indigo-200'
  }
}

export const CheatsheetBoard: React.FC<CheatsheetBoardProps> = ({
  payload,
  userVideo,
  onSelectNode,
  selectedNodeId,
  className,
}) => {
  const { toast } = useToast()
  const [searchQuery, setSearchQuery] = useState('')
  const [activeTypeFilter, setActiveTypeFilter] = useState<string>('all')
  const [copiedSnippet, setCopiedSnippet] = useState<string | null>(null)
  const [copiedAll, setCopiedAll] = useState(false)

  const {
    groups,
    isGrouped,
    isExpanded,
    toggleGroup,
    expandAll,
    collapseAll,
    getNodesForGroup,
    availableTypes,
  } = useGroupedNodes(payload, true)

  const nodes = useMemo(() => payload?.nodes || [], [payload])
  const takeaways = useMemo(() => payload?.takeaways || [], [payload])

  // Filter check
  const isMatch = useCallback(
    (node: KnowledgeNode) => {
      if (activeTypeFilter !== 'all' && node.node_type !== activeTypeFilter) {
        return false
      }
      if (!searchQuery.trim()) return true
      const q = searchQuery.toLowerCase()
      return (
        node.title.toLowerCase().includes(q) ||
        node.summary.toLowerCase().includes(q) ||
        node.category?.toLowerCase().includes(q) ||
        node.node_type?.toLowerCase().includes(q) ||
        node.sub_points?.some((p) => p.toLowerCase().includes(q))
      )
    },
    [searchQuery, activeTypeFilter]
  )

  const filteredNodes = useMemo(() => {
    return nodes.filter(isMatch)
  }, [nodes, isMatch])

  // Copy individual snippet
  const handleCopySnippet = (text: string, id: string, e: React.MouseEvent) => {
    e.stopPropagation()
    navigator.clipboard.writeText(text)
    setCopiedSnippet(id)
    toast.success('Snippet copied to clipboard')
    setTimeout(() => setCopiedSnippet(null), 2000)
  }

  // Generate full markdown
  const generateMarkdown = useCallback(() => {
    const mdLines: string[] = []
    mdLines.push(`# Cheatsheet: ${payload?.video_title || userVideo.video?.title || 'Video'}`)
    mdLines.push(`*Source: ${userVideo.video?.channel_name || 'YouTube'}*\n`)

    if (payload?.central_theme) {
      mdLines.push(`## Core Thesis\n> ${payload.central_theme}\n`)
    }

    if (takeaways.length > 0) {
      mdLines.push(`## Executive Takeaways`)
      takeaways.forEach((t) => mdLines.push(`- **${t}**`))
      mdLines.push('')
    }

    if (isGrouped && groups.length > 0) {
      groups.forEach((grp) => {
        mdLines.push(`## ${grp.label}`)
        if (grp.summary) mdLines.push(`*${grp.summary}*\n`)
        const cNodes = getNodesForGroup(grp.id)
        cNodes.forEach((n, i) => {
          mdLines.push(`### ${i + 1}. ${n.title} (${formatTime(n.start_seconds)})`)
          mdLines.push(`${n.summary}`)
          if (n.sub_points && n.sub_points.length > 0) {
            n.sub_points.forEach((p) => mdLines.push(`- ${p}`))
          }
          mdLines.push('')
        })
      })
    } else {
      mdLines.push(`## Topic Breakdown`)
      nodes.forEach((n, i) => {
        mdLines.push(`### ${i + 1}. ${n.title} (${formatTime(n.start_seconds)})`)
        mdLines.push(`${n.summary}`)
        if (n.sub_points && n.sub_points.length > 0) {
          n.sub_points.forEach((p) => mdLines.push(`- ${p}`))
        }
        mdLines.push('')
      })
    }
    return mdLines.join('\n')
  }, [payload, userVideo, takeaways, isGrouped, groups, getNodesForGroup, nodes])

  // Copy entire cheatsheet as Markdown
  const handleCopyAllMarkdown = () => {
    const md = generateMarkdown()
    navigator.clipboard.writeText(md)
    setCopiedAll(true)
    toast.success('Cheatsheet Markdown copied to clipboard!')
    setTimeout(() => setCopiedAll(false), 2000)
  }

  // Download entire cheatsheet as Markdown file
  const handleDownloadMarkdown = () => {
    const md = generateMarkdown()
    const blob = new Blob([md], { type: 'text/markdown;charset=utf-8;' })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    const sanitizedTitle = (payload?.video_title || userVideo.video?.title || 'cheatsheet')
      .replace(/[^a-z0-9]/gi, '_')
      .toLowerCase()
      .slice(0, 40)
    link.href = url
    link.download = `${sanitizedTitle}-cheatsheet.md`
    link.click()
    URL.revokeObjectURL(url)
    toast.success('Downloaded Markdown file!')
  }

  return (
    <div
      className={cn(
        'w-full h-full overflow-y-auto px-4 sm:px-6 lg:px-8 py-6 text-slate-800 bg-[#FBFBFD]',
        className
      )}
      style={{
        backgroundImage: 'radial-gradient(circle, #E2E8F0 1.2px, transparent 1.2px)',
        backgroundSize: '24px 24px',
      }}
    >
      <div className="max-w-6xl mx-auto space-y-6 pb-20">
        {/* ── Top Executive Takeaways Hero ── */}
        <div className="rounded-2xl p-5 sm:p-6 bg-white border border-slate-200/90 shadow-sm space-y-4 relative overflow-hidden">
          <div className="absolute top-0 left-0 right-0 h-1 bg-gradient-to-r from-amber-400 via-indigo-500 to-purple-500" />
          <div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
            <div>
              <div className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-xs font-semibold bg-amber-50 text-amber-800 border border-amber-200 mb-2">
                <Sparkles className="w-3.5 h-3.5 text-amber-600" />
                Executive Takeaways & Key Principles
              </div>
              <h2 className="text-base sm:text-lg font-bold text-slate-900 leading-snug">
                {payload?.central_theme || userVideo.video?.title}
              </h2>
            </div>

            <div className="flex items-center gap-2 shrink-0">
              {/* Copy Button with Informational Tooltip */}
              <div className="relative group">
                <button
                  type="button"
                  onClick={handleCopyAllMarkdown}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-semibold bg-white border border-slate-200 text-slate-700 hover:bg-slate-50 hover:text-slate-900 shadow-xs transition-all active:scale-95 cursor-pointer"
                  aria-label="Copy cheatsheet in Markdown format"
                >
                  {copiedAll ? (
                    <>
                      <Check className="w-3.5 h-3.5 text-emerald-600" />
                      <span>Copied!</span>
                    </>
                  ) : (
                    <>
                      <Copy className="w-3.5 h-3.5 text-slate-500" />
                      <span>Copy</span>
                    </>
                  )}
                </button>

                <div className="opacity-0 invisible group-hover:opacity-100 group-hover:visible transition-all duration-150 pointer-events-none absolute right-0 top-full mt-1.5 z-30 flex flex-col items-end">
                  <div className="w-2 h-2 mr-4 -mb-1 rotate-45 bg-slate-900" />
                  <div className="px-2.5 py-1.5 rounded-lg text-[11px] font-medium text-slate-100 bg-slate-900 shadow-lg whitespace-nowrap">
                    Copy entire cheatsheet to clipboard in Markdown format
                  </div>
                </div>
              </div>

              {/* Download Button with Informational Tooltip */}
              <div className="relative group">
                <button
                  type="button"
                  onClick={handleDownloadMarkdown}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-semibold bg-slate-900 text-white hover:bg-slate-800 shadow-xs transition-all active:scale-95 cursor-pointer"
                  aria-label="Download full Cheatsheet as a Markdown file"
                >
                  <Download className="w-3.5 h-3.5" />
                  <span>Download</span>
                </button>

                <div className="opacity-0 invisible group-hover:opacity-100 group-hover:visible transition-all duration-150 pointer-events-none absolute right-0 top-full mt-1.5 z-30 flex flex-col items-end">
                  <div className="w-2 h-2 mr-4 -mb-1 rotate-45 bg-slate-900" />
                  <div className="px-2.5 py-1.5 rounded-lg text-[11px] font-medium text-slate-100 bg-slate-900 shadow-lg whitespace-nowrap">
                    Download cheatsheet as an offline Markdown (.md) file
                  </div>
                </div>
              </div>
            </div>
          </div>

          {/* Takeaways List */}
          {takeaways.length > 0 && (
            <div className="grid grid-cols-1 md:grid-cols-3 gap-3 pt-2">
              {takeaways.map((takeaway, idx) => (
                <div
                  key={`takeaway-${idx}`}
                  className="p-3.5 rounded-xl bg-gradient-to-br from-amber-50/70 to-orange-50/30 border border-amber-200/70 text-xs text-amber-950 leading-relaxed font-medium flex items-start gap-2.5 shadow-xs hover:border-amber-300 transition-colors"
                >
                  <span className="w-5 h-5 rounded-md bg-amber-100 text-amber-800 font-bold text-[10px] flex items-center justify-center shrink-0 mt-0.5 border border-amber-200">
                    0{idx + 1}
                  </span>
                  <span>{takeaway}</span>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* ── Quick-Jump Chapter Navigation (when grouped) ── */}
        {isGrouped && groups.length > 1 && (
          <div className="sticky top-2 z-20 flex items-center justify-between gap-3 px-3.5 py-2 rounded-xl bg-white/95 backdrop-blur-md border border-slate-200 shadow-xs">
            <div className="flex items-center gap-1.5 overflow-x-auto scrollbar-none py-0.5 min-w-0">
              <span className="text-[11px] font-semibold text-slate-500 whitespace-nowrap mr-1">
                Jump to:
              </span>
              {groups.map((group) => (
                <button
                  key={`jump-${group.id}`}
                  type="button"
                  onClick={() => {
                    if (!isExpanded(group.id)) toggleGroup(group.id)
                    const el = document.getElementById(`section-${group.id}`)
                    if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' })
                  }}
                  className="px-2.5 py-1 rounded-lg text-xs font-medium whitespace-nowrap transition-colors bg-slate-50 hover:bg-indigo-50 hover:text-indigo-700 border border-slate-200 text-slate-700 shrink-0"
                >
                  <span className="font-bold text-indigo-600 mr-1">{group.order}.</span>
                  {group.label.replace(/^Section \d+:?\s*/i, '')}
                </button>
              ))}
            </div>

            <div className="flex items-center gap-1.5 shrink-0 pl-2 border-l border-slate-200">
              <button
                type="button"
                onClick={expandAll}
                className="text-[11px] font-medium text-slate-600 hover:text-indigo-600 px-2 py-0.5 rounded hover:bg-slate-100 transition-colors"
                title="Expand all sections"
              >
                Expand all
              </button>
              <span className="text-slate-300">|</span>
              <button
                type="button"
                onClick={collapseAll}
                className="text-[11px] font-medium text-slate-600 hover:text-indigo-600 px-2 py-0.5 rounded hover:bg-slate-100 transition-colors"
                title="Collapse all sections"
              >
                Collapse
              </button>
            </div>
          </div>
        )}

        {/* ── Filter Bar ── */}
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 p-3 rounded-xl bg-white border border-slate-200 shadow-xs">
          <div className="flex items-center gap-2 flex-wrap">
            <span className="text-xs font-semibold text-slate-700 flex items-center gap-1.5 mr-2">
              <Layers className="w-3.5 h-3.5 text-indigo-600" />
              Filter by:
            </span>

            <button
              type="button"
              onClick={() => setActiveTypeFilter('all')}
              className={cn(
                'text-[10px] px-2.5 py-1 rounded-full border transition-all font-medium',
                activeTypeFilter === 'all'
                  ? 'bg-indigo-50 border-indigo-300 text-indigo-700 shadow-xs'
                  : 'bg-white border-slate-200 text-slate-600 hover:bg-slate-50'
              )}
            >
              All Types
            </button>

            {availableTypes.map((type) => (
              <button
                key={type}
                type="button"
                onClick={() => setActiveTypeFilter(type)}
                className={cn(
                  'text-[10px] px-2.5 py-1 rounded-full border capitalize transition-all font-medium',
                  activeTypeFilter === type
                    ? 'bg-indigo-50 border-indigo-300 text-indigo-700 shadow-xs'
                    : 'bg-white border-slate-200 text-slate-600 hover:bg-slate-50'
                )}
              >
                {type}
              </button>
            ))}
          </div>

          <div className="relative w-full sm:w-56">
            <Search className="w-3 h-3 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none" />
            <input
              type="text"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Search reference rules..."
              className="w-full pl-7 pr-2.5 py-1 text-xs rounded-lg bg-slate-50 border border-slate-200 text-slate-800 placeholder-slate-400 focus:outline-none focus:ring-1 focus:ring-indigo-500"
            />
          </div>
        </div>

        {/* ── Empty search state ── */}
        {filteredNodes.length === 0 && (
          <div className="p-12 text-center rounded-2xl bg-white border border-slate-200 shadow-xs space-y-3">
            <div className="w-10 h-10 rounded-full bg-slate-100 text-slate-400 flex items-center justify-center mx-auto">
              <Search className="w-5 h-5" />
            </div>
            <h4 className="text-sm font-semibold text-slate-800">No matching reference points</h4>
            <p className="text-xs text-slate-500 max-w-sm mx-auto">
              No items match &quot;{searchQuery}&quot;{' '}
              {activeTypeFilter !== 'all' ? `with type &quot;${activeTypeFilter}&quot;` : ''}.
            </p>
            <button
              type="button"
              onClick={() => {
                setSearchQuery('')
                setActiveTypeFilter('all')
              }}
              className="px-3 py-1.5 rounded-lg text-xs font-medium bg-slate-100 hover:bg-slate-200 text-slate-700 transition-colors"
            >
              Reset filters
            </button>
          </div>
        )}

        {/* ── Categorized Sections Accordion / Bento Grid ── */}
        {isGrouped ? (
          <div className="space-y-6">
            {groups.map((group) => {
              const exp = isExpanded(group.id)
              const groupNodes = getNodesForGroup(group.id).filter(isMatch)
              if (groupNodes.length === 0 && searchQuery) return null

              return (
                <div
                  key={group.id}
                  id={`section-${group.id}`}
                  className="rounded-2xl border border-slate-200 bg-white shadow-xs overflow-hidden scroll-mt-14"
                >
                  {/* Category Header */}
                  <div
                    onClick={() => toggleGroup(group.id)}
                    className="p-4 flex items-center justify-between cursor-pointer select-none bg-slate-50/70 border-b border-slate-200/80 hover:bg-slate-100/70 transition-colors"
                  >
                    <div className="flex items-center gap-2.5">
                      <div className="w-7 h-7 rounded-lg bg-indigo-50 border border-indigo-200 text-indigo-600 flex items-center justify-center font-bold text-xs">
                        {group.order}
                      </div>
                      <div>
                        <h3 className="text-sm font-bold text-slate-800">
                          {group.label.replace(/^Section \d+:?\s*/i, '')}
                        </h3>
                        {group.summary && (
                          <p className="text-[11px] text-slate-500 mt-0.5">{group.summary}</p>
                        )}
                      </div>
                    </div>
                    <div className="flex items-center gap-2">
                      <span className="text-[10px] font-mono px-2 py-0.5 rounded-full bg-white border border-slate-200 text-slate-600">
                        {groupNodes.length} items
                      </span>
                      {exp ? (
                        <ChevronDown className="w-4 h-4 text-slate-400" />
                      ) : (
                        <ChevronRight className="w-4 h-4 text-slate-400" />
                      )}
                    </div>
                  </div>

                  {/* Section Cards */}
                  {exp && (
                    <div className="p-4 grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3.5">
                      {groupNodes.map((node) => {
                        const isSelected = selectedNodeId === node.id

                        return (
                          <div
                            key={node.id}
                            onClick={() => onSelectNode(node)}
                            className={cn(
                              'p-3.5 rounded-xl border bg-white shadow-xs hover:shadow-md cursor-pointer transition-all duration-200 flex flex-col justify-between group',
                              isSelected
                                ? 'border-indigo-600 ring-2 ring-indigo-500/20 shadow-md'
                                : 'border-slate-200 hover:border-slate-300'
                            )}
                          >
                            <div>
                              <div className="flex items-center justify-between gap-2 mb-1.5">
                                <span className="inline-flex items-center gap-1 text-[10px] font-mono font-semibold px-2 py-0.5 rounded bg-slate-100 text-slate-700 group-hover:bg-indigo-50 group-hover:text-indigo-700 transition-colors">
                                  <Play className="w-2.5 h-2.5 opacity-60 group-hover:opacity-100" />
                                  {formatTime(node.start_seconds)}
                                </span>
                                {node.node_type && (
                                  <span
                                    className={cn(
                                      'text-[10px] px-2 py-0.5 rounded-full capitalize font-medium border',
                                      getNodeTypeBadgeClasses(node.node_type)
                                    )}
                                  >
                                    {node.node_type}
                                  </span>
                                )}
                              </div>
                              <h4 className="text-xs font-bold text-slate-800 group-hover:text-indigo-600 transition-colors">
                                {node.title}
                              </h4>
                              <p className="mt-1 text-xs text-slate-500 leading-relaxed line-clamp-3">
                                {node.summary}
                              </p>

                              {node.sub_points && node.sub_points.length > 0 && (
                                <ul className="mt-2 space-y-1 border-t border-slate-100 pt-2">
                                  {node.sub_points.map((p, pIdx) => (
                                    <li key={pIdx} className="text-[11px] text-slate-600 flex items-start gap-1.5">
                                      <span className="text-indigo-500 font-bold">•</span>
                                      <span>{p}</span>
                                    </li>
                                  ))}
                                </ul>
                              )}
                            </div>

                            <div className="mt-3 pt-2 border-t border-slate-100 flex items-center justify-between text-[11px] text-slate-400">
                              <span className="font-mono text-[10px]">Click to inspect</span>
                              <button
                                type="button"
                                onClick={(e) => handleCopySnippet(`${node.title}: ${node.summary}`, node.id, e)}
                                className="p-1 hover:text-slate-800 transition-colors"
                                title="Copy snippet"
                              >
                                {copiedSnippet === node.id ? (
                                  <Check className="w-3.5 h-3.5 text-emerald-600" />
                                ) : (
                                  <Copy className="w-3.5 h-3.5" />
                                )}
                              </button>
                            </div>
                          </div>
                        )
                      })}
                    </div>
                  )}
                </div>
              )
            })}
          </div>
        ) : (
          /* Flat Cards */
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3.5">
            {filteredNodes.map((node) => (
              <div
                key={node.id}
                onClick={() => onSelectNode(node)}
                className="p-3.5 rounded-xl border border-slate-200 bg-white shadow-xs hover:shadow-md cursor-pointer transition-all"
              >
                <div className="flex items-center justify-between gap-2 mb-1.5">
                  <span className="inline-flex items-center gap-1 text-[10px] font-mono font-semibold px-2 py-0.5 rounded bg-slate-100 text-slate-700">
                    <Play className="w-2.5 h-2.5 opacity-60" />
                    {formatTime(node.start_seconds)}
                  </span>
                  {node.node_type && (
                    <span
                      className={cn(
                        'text-[10px] px-2 py-0.5 rounded-full capitalize font-medium border',
                        getNodeTypeBadgeClasses(node.node_type)
                      )}
                    >
                      {node.node_type}
                    </span>
                  )}
                </div>
                <h4 className="text-xs font-bold text-slate-800">{node.title}</h4>
                <p className="mt-1 text-xs text-slate-500">{node.summary}</p>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}

export default CheatsheetBoard
