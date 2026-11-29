// ============================================================
// VidMind AI — Timeline Stream Canvas Component (Dual-Mode Horizontal)
// components/canvas/formats/TimelineStream.tsx
//
// Horizontal dual-sided chronological stream matching reference design:
//   • Dual-mode architecture:
//       - Direct Mode (<= 10 nodes): Single horizontal segmented spine
//         with alternating top/bottom mint cards and vertical stalks.
//       - Hierarchical Mode (> 10 nodes): Macro timeline showing chapters
//         along the video time axis. Clicking a chapter triggers smooth
//         camera flight (flyTo) to reveal that chapter's child timeline.
//   • Option B Card Content: Bold Title + 2-line truncated summary + timestamp.
//   • CanvasShell integration: Pan, zoom, minimap, search, type filter chips.
//   • "Back to Overview" and "Expand All" toolbar controls.
// ============================================================

import React, { useState, useMemo, useCallback } from 'react'
import {
  Clock,
  Layers,
  Maximize2,
  Minimize2,
  ChevronRight,
  ArrowLeft,
  Sparkles,
} from 'lucide-react'
import { cn } from '@/utils/cn'
import { CanvasShell } from '../CanvasShell'
import { useGroupedNodes } from '@/hooks/useGroupedNodes'
import type {
  KnowledgeFormatPayload,
  KnowledgeGroup,
  KnowledgeNode,
  KnowledgeNodeType,
  UserVideo,
} from '@/types'

export interface TimelineStreamProps {
  payload: KnowledgeFormatPayload
  userVideo: UserVideo
  onSelectNode: (node: KnowledgeNode) => void
  selectedNodeId?: string | null
  className?: string
}

function formatTime(seconds: number): string {
  if (isNaN(seconds) || seconds < 0) return '00:00'
  const m = Math.floor(seconds / 60)
  const s = Math.floor(seconds % 60)
  return `${m}:${s < 10 ? '0' : ''}${s}`
}

function cleanGroupLabel(label: string): string {
  return label
    .replace(/^(branch|segment|part|chapter|section|pillar|cluster|phase|stage|domain|era)\s*\d+[:\-]?\s*/i, '')
    .trim()
}

export const TimelineStream: React.FC<TimelineStreamProps> = ({
  payload,
  userVideo,
  onSelectNode,
  selectedNodeId,
  className,
}) => {
  const [searchQuery, setSearchQuery] = useState('')
  const [activeTypeFilter, setActiveTypeFilter] = useState<string>('all')
  const [hoveredNodeId, setHoveredNodeId] = useState<string | null>(null)
  const [focusedGroupId, setFocusedGroupId] = useState<string | null>(null)

  const nodes = useMemo(() => {
    const list = payload?.nodes || []
    return [...list].sort((a, b) => a.start_seconds - b.start_seconds)
  }, [payload])

  const totalDuration = useMemo(() => {
    if (userVideo.video?.duration_seconds && userVideo.video.duration_seconds > 0) {
      return userVideo.video.duration_seconds
    }
    const lastNode = nodes[nodes.length - 1]
    return lastNode ? Math.max(lastNode.end_seconds, 1) : 2400
  }, [userVideo, nodes])

  // Grouping hook (clusters into chapters/eras)
  const {
    groups,
    isGrouped,
    isExpanded,
    toggleGroup,
    expandOnly,
    expandAll,
    collapseAll,
    getNodesForGroup,
    availableTypes,
  } = useGroupedNodes(payload, false)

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

  // Determine if hierarchical mode is active (nodes > 10 and grouped)
  const isHierarchical = useMemo(() => {
    return nodes.length > 10 && isGrouped && groups.length > 1
  }, [nodes.length, isGrouped, groups.length])

  // ── Layout Calculations ────────────────────────────────────

  // Direct Mode Layout (nodes <= 10 or ungrouped)
  const directLayout = useMemo(() => {
    if (isHierarchical) return null

    const matchedNodes = nodes.filter(isMatch)
    const count = matchedNodes.length
    const barWidth = Math.max(1000, count * 220)
    const spineY = 0
    const cardWidth = 220
    const cardHeight = 120
    const stalkLength = 90

    // Position each node along the horizontal bar
    const nodeItems = matchedNodes.map((node, idx) => {
      const isTop = idx % 2 === 0
      const pct = totalDuration > 0 ? node.start_seconds / totalDuration : idx / Math.max(count - 1, 1)
      const rawX = -barWidth / 2 + 70 + pct * (barWidth - 140)

      // Card bounding box
      const cardY = isTop ? spineY - stalkLength - cardHeight / 2 : spineY + stalkLength + cardHeight / 2
      const stalkY1 = spineY
      const stalkY2 = isTop ? cardY + cardHeight / 2 : cardY - cardHeight / 2

      return {
        node,
        x: rawX,
        y: cardY,
        cardWidth,
        cardHeight,
        isTop,
        stalkY1,
        stalkY2,
      }
    })

    // Enforce minimum horizontal separation between cards on the same side
    for (let i = 0; i < nodeItems.length; i++) {
      for (let j = i + 1; j < nodeItems.length; j++) {
        if (nodeItems[i].isTop === nodeItems[j].isTop) {
          const diff = nodeItems[j].x - nodeItems[i].x
          if (diff < 230) {
            nodeItems[j].x = nodeItems[i].x + 230
          }
        }
      }
    }

    return {
      barWidth,
      spineY,
      nodeItems,
    }
  }, [isHierarchical, nodes, isMatch, totalDuration])

  // Hierarchical Mode Layout (nodes > 10)
  const hierarchicalLayout = useMemo(() => {
    if (!isHierarchical) return null

    const barWidth = Math.max(1200, groups.length * 300)
    const spineY = -120
    const groupCardW = 260
    const groupCardH = 110
    const stalkLength = 80

    // Computed chapter groups along the macro axis
    const groupItems = groups.map((grp, idx) => {
      const cNodes = getNodesForGroup(grp.id).filter(isMatch)
      const allGroupNodes = getNodesForGroup(grp.id)
      const startSec = allGroupNodes.length > 0 ? allGroupNodes[0].start_seconds : 0
      const endSec = allGroupNodes.length > 0 ? allGroupNodes[allGroupNodes.length - 1].end_seconds : 0

      // Proportional or even distribution along macro axis
      const pct =
        totalDuration > 0
          ? (startSec + (endSec - startSec) / 2) / totalDuration
          : idx / Math.max(groups.length - 1, 1)
      const x = -barWidth / 2 + 100 + pct * (barWidth - 200)

      const isTop = idx % 2 === 0
      const cardY = isTop ? spineY - stalkLength - groupCardH / 2 : spineY + stalkLength + groupCardH / 2
      const stalkY1 = spineY
      const stalkY2 = isTop ? cardY + groupCardH / 2 : cardY - groupCardH / 2

      // Child timeline layout for this group
      const childCount = cNodes.length
      const childBarWidth = Math.max(760, childCount * 220)
      const childSpineY = 280
      const childCardW = 210
      const childCardH = 124
      const childStalkLen = 75

      const childItems = cNodes.map((cNode, cIdx) => {
        const cIsTop = cIdx % 2 === 0
        const cSpan = Math.max(endSec - startSec, 1)
        const cPct = cSpan > 0 ? (cNode.start_seconds - startSec) / cSpan : cIdx / Math.max(childCount - 1, 1)
        const cRawX = x - childBarWidth / 2 + 50 + cPct * (childBarWidth - 100)

        const cCardY = cIsTop
          ? childSpineY - childStalkLen - childCardH / 2
          : childSpineY + childStalkLen + childCardH / 2
        const cStalkY1 = childSpineY
        const cStalkY2 = cIsTop ? cCardY + childCardH / 2 : cCardY - childCardH / 2

        return {
          node: cNode,
          x: cRawX,
          y: cCardY,
          cardWidth: childCardW,
          cardHeight: childCardH,
          isTop: cIsTop,
          stalkY1: cStalkY1,
          stalkY2: cStalkY2,
        }
      })

      // Push overlapping child cards apart
      for (let i = 0; i < childItems.length; i++) {
        for (let j = i + 1; j < childItems.length; j++) {
          if (childItems[i].isTop === childItems[j].isTop) {
            const diff = childItems[j].x - childItems[i].x
            if (diff < 220) {
              childItems[j].x = childItems[i].x + 220
            }
          }
        }
      }

      return {
        group: grp,
        startSec,
        endSec,
        x,
        y: cardY,
        cardWidth: groupCardW,
        cardHeight: groupCardH,
        isTop,
        stalkY1,
        stalkY2,
        nodes: cNodes,
        childBarWidth,
        childSpineY,
        childItems,
      }
    })

    // Separate overlapping macro group cards
    for (let i = 0; i < groupItems.length; i++) {
      for (let j = i + 1; j < groupItems.length; j++) {
        if (groupItems[i].isTop === groupItems[j].isTop) {
          const diff = groupItems[j].x - groupItems[i].x
          if (diff < 270) {
            groupItems[j].x = groupItems[i].x + 270
          }
        }
      }
    }

    return {
      barWidth,
      spineY,
      groupItems,
    }
  }, [isHierarchical, groups, getNodesForGroup, isMatch, totalDuration])

  // Minimap nodes
  const minimapNodes = useMemo(() => {
    if (directLayout) {
      return directLayout.nodeItems.map(({ node, x, y }) => ({
        id: node.id,
        x,
        y,
        color: '#0D9488',
      }))
    }
    if (hierarchicalLayout) {
      const list: Array<{ id: string; x: number; y: number; color: string }> = []
      hierarchicalLayout.groupItems.forEach((g) => {
        const isDimmed = focusedGroupId !== null && focusedGroupId !== g.group.id
        list.push({
          id: g.group.id,
          x: g.x,
          y: g.y,
          color: isDimmed ? '#CBD5E1' : '#4F46E5',
        })
        if (isExpanded(g.group.id)) {
          g.childItems.forEach((c) => {
            list.push({ id: c.node.id, x: c.x, y: c.y, color: '#0D9488' })
          })
        }
      })
      return list
    }
    return []
  }, [directLayout, hierarchicalLayout, isExpanded, focusedGroupId])

  return (
    <CanvasShell
      formatName="Timeline"
      formatDescription="Horizontal dual-sided chronological stream and chapter progression"
      accentColor="#0D9488"
      accentGlow="rgba(13, 148, 136, 0.25)"
      nodeCount={nodes.length}
      centralTheme={payload.central_theme}
      icon={Clock}
      payload={payload}
      userVideo={userVideo}
      searchQuery={searchQuery}
      onSearchChange={setSearchQuery}
      typeFilter={activeTypeFilter}
      onTypeFilterChange={setActiveTypeFilter}
      availableTypes={availableTypes}
      minimapNodes={minimapNodes}
      onBackToOverview={() => {
        setFocusedGroupId(null)
        collapseAll()
      }}
      initialZoom={0.75}
      className={className}
    >
      {({ flyTo, resetCamera, isFocused }) => {
        // Handle chapter group click: smooth camera flight + reveal child timeline
        const handleGroupClick = (groupId: string, targetX: number, targetY: number) => {
          if (focusedGroupId === groupId) {
            // Already focused: reset back to overview
            resetCamera()
            setFocusedGroupId(null)
            collapseAll()
          } else {
            setFocusedGroupId(groupId)
            expandOnly(groupId)
            // Fly camera to center the chapter and its expanded child timeline (y = 120)
            flyTo(targetX, targetY + 160, 0.85)
          }
        }

        return (
          <div className="absolute left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2 w-0 h-0">
            {/* ── Top Floating Toolbar (Hierarchical Mode) ── */}
            {isHierarchical && hierarchicalLayout && (
              <div className="absolute -top-[380px] left-0 -translate-x-1/2 z-30 flex items-center gap-2 bg-white/95 border border-slate-200/90 backdrop-blur-md px-4 py-1.5 rounded-full shadow-lg shadow-slate-900/5 whitespace-nowrap w-max shrink-0">
                <span className="text-[11px] font-semibold text-slate-700 flex items-center gap-1.5">
                  <Layers className="w-3.5 h-3.5 text-teal-600" />
                  {groups.length} Chapters ({nodes.length} Milestones)
                </span>

                <div className="w-[1px] h-3 bg-slate-200 mx-1" />

                {focusedGroupId ? (
                  <button
                    type="button"
                    onClick={() => {
                      resetCamera()
                      setFocusedGroupId(null)
                      collapseAll()
                    }}
                    className="text-[11px] text-teal-700 hover:text-teal-900 px-2 py-0.5 rounded hover:bg-teal-50 flex items-center gap-1 font-semibold transition-colors"
                  >
                    <ArrowLeft className="w-3 h-3 text-teal-600" />
                    Back to All Chapters
                  </button>
                ) : (
                  <>
                    <button
                      type="button"
                      onClick={expandAll}
                      className="text-[10px] text-slate-600 hover:text-slate-900 px-2 py-0.5 rounded hover:bg-slate-100 flex items-center gap-1 transition-colors"
                      title="Expand All Chapters"
                    >
                      <Maximize2 className="w-3 h-3 text-slate-400" />
                      Expand All
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        collapseAll()
                        resetCamera()
                        setFocusedGroupId(null)
                      }}
                      className="text-[10px] text-slate-600 hover:text-slate-900 px-2 py-0.5 rounded hover:bg-slate-100 flex items-center gap-1 transition-colors"
                      title="Collapse to Overview"
                    >
                      <Minimize2 className="w-3 h-3 text-slate-400" />
                      Overview
                    </button>
                  </>
                )}
              </div>
            )}

            {/* ══════════════════════════════════════════════════════════ */}
            {/* DIRECT MODE (<= 10 Nodes)                                 */}
            {/* ══════════════════════════════════════════════════════════ */}
            {directLayout && (
              <>
                {/* SVG Layer for Vertical Connector Stalks */}
                <svg
                  className="pointer-events-none absolute z-0 max-w-none max-h-none"
                  style={{
                    left: -2500,
                    top: -2500,
                    width: 5000,
                    height: 5000,
                    overflow: 'visible',
                  }}
                  viewBox="-2500 -2500 5000 5000"
                >
                  {directLayout.nodeItems.map(({ node, x, stalkY1, stalkY2 }) => (
                    <g key={`stalk-${node.id}`}>
                      {/* Vertical line connecting card to spine */}
                      <line
                        x1={x}
                        y1={stalkY1}
                        x2={x}
                        y2={stalkY2}
                        stroke="#94A3B8"
                        strokeWidth={1.5}
                      />
                      {/* Anchor dot on spine */}
                      <circle
                        cx={x}
                        cy={stalkY1}
                        r={4}
                        fill="#0D9488"
                        stroke="#FFFFFF"
                        strokeWidth={2}
                      />
                    </g>
                  ))}
                </svg>

                {/* Central Horizontal Spine (Lavender Segmented Bar) */}
                <div
                  style={{
                    position: 'absolute',
                    left: -directLayout.barWidth / 2,
                    top: directLayout.spineY - 20,
                    width: directLayout.barWidth,
                    height: 40,
                  }}
                  className="rounded-2xl border bg-[#EEF0FF] border-[#C7D2FE] flex items-center justify-between px-6 shadow-xs select-none z-10"
                >
                  <div className="flex items-center gap-2 text-xs font-semibold text-[#312E81]">
                    <Clock className="w-3.5 h-3.5 text-indigo-600" />
                    <span>Video Timeline</span>
                  </div>

                  {/* Chapter segment divisions if available */}
                  {groups.length > 1 && (
                    <div className="flex items-center gap-6 text-[11px] font-medium text-[#4338CA]">
                      {groups.map((grp) => (
                        <span key={grp.id}>{cleanGroupLabel(grp.label)}</span>
                      ))}
                    </div>
                  )}

                  <div className="text-[11px] font-mono text-slate-500 font-medium">
                    Total: {formatTime(totalDuration)}
                  </div>
                </div>

                {/* Extremity Timestamps below the spine */}
                <div
                  style={{
                    position: 'absolute',
                    left: -directLayout.barWidth / 2,
                    top: directLayout.spineY + 26,
                  }}
                  className="text-xs font-mono text-slate-500 font-semibold"
                >
                  0:00
                </div>
                <div
                  style={{
                    position: 'absolute',
                    left: directLayout.barWidth / 2 - 36,
                    top: directLayout.spineY + 26,
                  }}
                  className="text-xs font-mono text-slate-500 font-semibold"
                >
                  {formatTime(totalDuration)}
                </div>

                {/* Milestone Cards (Option B: Title + Summary + Timestamp) */}
                {directLayout.nodeItems.map(({ node, x, y, cardWidth }) => {
                  const isSelected = selectedNodeId === node.id
                  const isHovered = hoveredNodeId === node.id

                  return (
                    <div
                      key={`card-${node.id}`}
                      style={{
                        position: 'absolute',
                        left: x - cardWidth / 2,
                        top: y - 56,
                        width: cardWidth,
                      }}
                      onMouseEnter={() => setHoveredNodeId(node.id)}
                      onMouseLeave={() => setHoveredNodeId(null)}
                      onClick={() => onSelectNode(node)}
                      className={cn(
                        'rounded-2xl border-2 p-3 text-center cursor-pointer transition-all duration-200 select-none shadow-xs z-20',
                        'bg-[#E6F5F0] border-[#0D9488] text-[#064E3B] hover:shadow-md hover:scale-[1.02]',
                        isSelected && 'ring-4 ring-teal-500/30 scale-105 shadow-md',
                        isHovered && 'border-teal-700'
                      )}
                    >
                      {/* Title */}
                      <div className="text-xs font-bold leading-snug line-clamp-2">
                        {node.title}
                      </div>

                      {/* Summary (Option B) */}
                      {node.summary && (
                        <p className="mt-1 text-[11px] text-[#065F46]/85 line-clamp-2 leading-tight text-center">
                          {node.summary}
                        </p>
                      )}

                      {/* Timestamp */}
                      <div className="mt-1.5 text-[11px] font-mono font-semibold text-[#047857] flex items-center justify-center gap-1">
                        <Clock className="w-3 h-3" />
                        <span>{formatTime(node.start_seconds)}</span>
                      </div>
                    </div>
                  )
                })}
              </>
            )}

            {/* ══════════════════════════════════════════════════════════ */}
            {/* HIERARCHICAL MODE (> 10 Nodes)                             */}
            {/* ══════════════════════════════════════════════════════════ */}
            {hierarchicalLayout && (
              <>
                {/* SVG Layer for Macro Spine Stalks */}
                <svg
                  className="pointer-events-none absolute z-0 max-w-none max-h-none"
                  style={{
                    left: -2500,
                    top: -2500,
                    width: 5000,
                    height: 5000,
                    overflow: 'visible',
                  }}
                  viewBox="-2500 -2500 5000 5000"
                >
                  {hierarchicalLayout.groupItems.map(({ group, x, stalkY1, stalkY2 }) => {
                    const isDimmed = focusedGroupId !== null && focusedGroupId !== group.id
                    return (
                      <g
                        key={`macro-stalk-${group.id}`}
                        className={cn('transition-opacity duration-300', isDimmed ? 'opacity-25' : 'opacity-100')}
                      >
                        <line
                          x1={x}
                          y1={stalkY1}
                          x2={x}
                          y2={stalkY2}
                          stroke="#94A3B8"
                          strokeWidth={2}
                        />
                        <circle
                          cx={x}
                          cy={stalkY1}
                          r={4.5}
                          fill="#4F46E5"
                          stroke="#FFFFFF"
                          strokeWidth={2}
                        />
                      </g>
                    )
                  })}

                  {/* Child Timeline SVG Stalks for Expanded Groups */}
                  {hierarchicalLayout.groupItems.map((g) => {
                    if (!isExpanded(g.group.id)) return null
                    return (
                      <g key={`child-stalks-${g.group.id}`}>
                        {/* Connecting stalk from macro group card to child timeline */}
                        <line
                          x1={g.x}
                          y1={g.y + g.cardHeight / 2}
                          x2={g.x}
                          y2={g.childSpineY - 18}
                          stroke="#6366F1"
                          strokeWidth={2}
                          strokeDasharray="4 4"
                        />

                        {/* Child node stalks */}
                        {g.childItems.map(({ node, x, stalkY1, stalkY2 }) => (
                          <g key={`c-stalk-${node.id}`}>
                            <line
                              x1={x}
                              y1={stalkY1}
                              x2={x}
                              y2={stalkY2}
                              stroke="#94A3B8"
                              strokeWidth={1.5}
                            />
                            <circle
                              cx={x}
                              cy={stalkY1}
                              r={3.5}
                              fill="#0D9488"
                              stroke="#FFFFFF"
                              strokeWidth={2}
                            />
                          </g>
                        ))}
                      </g>
                    )
                  })}
                </svg>

                {/* Macro Horizontal Spine (Lavender Bar) */}
                <div
                  style={{
                    position: 'absolute',
                    left: -hierarchicalLayout.barWidth / 2,
                    top: hierarchicalLayout.spineY - 20,
                    width: hierarchicalLayout.barWidth,
                    height: 40,
                  }}
                  className="rounded-2xl border bg-[#EEF0FF] border-[#C7D2FE] flex items-center justify-between px-6 shadow-xs select-none z-10"
                >
                  <div className="flex items-center gap-2 text-xs font-semibold text-[#312E81]">
                    <Clock className="w-3.5 h-3.5 text-indigo-600" />
                    <span>Video Chapter Timeline</span>
                  </div>

                  <div className="text-[11px] font-mono text-[#4338CA] font-medium">
                    Total Duration: {formatTime(totalDuration)}
                  </div>
                </div>

                {/* Extremity Timestamps */}
                <div
                  style={{
                    position: 'absolute',
                    left: -hierarchicalLayout.barWidth / 2,
                    top: hierarchicalLayout.spineY + 26,
                  }}
                  className="text-xs font-mono text-slate-500 font-semibold"
                >
                  0:00
                </div>
                <div
                  style={{
                    position: 'absolute',
                    left: hierarchicalLayout.barWidth / 2 - 36,
                    top: hierarchicalLayout.spineY + 26,
                  }}
                  className="text-xs font-mono text-slate-500 font-semibold"
                >
                  {formatTime(totalDuration)}
                </div>

                {/* Chapter Group Cards along the Macro Axis */}
                {hierarchicalLayout.groupItems.map((g) => {
                  const isExp = isExpanded(g.group.id)
                  const isFocusedGroup = focusedGroupId === g.group.id
                  const isDimmed = focusedGroupId !== null && !isFocusedGroup

                  return (
                    <div
                      key={`grp-card-${g.group.id}`}
                      style={{
                        position: 'absolute',
                        left: g.x - g.cardWidth / 2,
                        top: g.y - g.cardHeight / 2,
                        width: g.cardWidth,
                      }}
                      onClick={() => handleGroupClick(g.group.id, g.x, g.y)}
                      className={cn(
                        'rounded-2xl border-2 p-3 text-center cursor-pointer transition-all duration-300 select-none shadow-xs z-20',
                        isFocusedGroup
                          ? 'bg-[#EEF0FF] border-[#4F46E5] ring-4 ring-indigo-500/25 shadow-md scale-105 opacity-100'
                          : isDimmed
                          ? 'bg-white border-[#E2E8F0] opacity-30 hover:opacity-85 hover:border-indigo-300 scale-95'
                          : 'bg-white border-[#C7D2FE] hover:border-indigo-400 hover:shadow-md hover:scale-[1.02] opacity-100'
                      )}
                    >
                      <div className="flex items-center justify-between gap-1 text-[10px] font-mono font-semibold text-indigo-600 mb-1">
                        <span>Chapter {g.group.order}</span>
                        <span>
                          {formatTime(g.startSec)} → {formatTime(g.endSec)}
                        </span>
                      </div>

                      <div className="text-xs font-bold text-slate-800 line-clamp-1">
                        {cleanGroupLabel(g.group.label)}
                      </div>

                      <div className="mt-1.5 flex items-center justify-center gap-1.5 text-[10px] text-indigo-600 font-semibold">
                        <Layers className="w-3 h-3" />
                        <span>{g.nodes.length} milestones</span>
                        <ChevronRight
                          className={cn(
                            'w-3 h-3 transition-transform',
                            isExp && 'rotate-90 text-indigo-700'
                          )}
                        />
                      </div>
                    </div>
                  )
                })}

                {/* Expanded Child Timelines */}
                {hierarchicalLayout.groupItems.map((g) => {
                  if (!isExpanded(g.group.id)) return null

                  return (
                    <React.Fragment key={`child-timeline-${g.group.id}`}>
                      {/* Child Spine */}
                      <div
                        style={{
                          position: 'absolute',
                          left: g.x - g.childBarWidth / 2,
                          top: g.childSpineY - 18,
                          width: g.childBarWidth,
                          height: 36,
                        }}
                        className="rounded-xl border bg-[#F0FDF4] border-[#86EFAC] flex items-center justify-between px-5 shadow-xs select-none z-10"
                      >
                        <div className="flex items-center gap-1.5 text-[11px] font-bold text-teal-900">
                          <Clock className="w-3.5 h-3.5 text-teal-600" />
                          <span>
                            {cleanGroupLabel(g.group.label)} ({g.nodes.length} Milestones)
                          </span>
                        </div>
                        <div className="text-[10px] font-mono text-teal-800 font-semibold">
                          {formatTime(g.startSec)} – {formatTime(g.endSec)}
                        </div>
                      </div>

                      {/* Child Milestone Cards (Option B) */}
                      {g.childItems.map(({ node, x, y, cardWidth }) => {
                        const isSelected = selectedNodeId === node.id
                        const isHovered = hoveredNodeId === node.id

                        return (
                          <div
                            key={`c-card-${node.id}`}
                            style={{
                              position: 'absolute',
                              left: x - cardWidth / 2,
                              top: y - 56,
                              width: cardWidth,
                            }}
                            onMouseEnter={() => setHoveredNodeId(node.id)}
                            onMouseLeave={() => setHoveredNodeId(null)}
                            onClick={() => onSelectNode(node)}
                            className={cn(
                              'rounded-2xl border-2 p-3 text-center cursor-pointer transition-all duration-200 select-none shadow-xs z-20',
                              'bg-[#E6F5F0] border-[#0D9488] text-[#064E3B] hover:shadow-md hover:scale-[1.02]',
                              isSelected && 'ring-4 ring-teal-500/30 scale-105 shadow-md',
                              isHovered && 'border-teal-700'
                            )}
                          >
                            <div className="text-xs font-bold leading-snug line-clamp-2">
                              {node.title}
                            </div>

                            {node.summary && (
                              <p className="mt-1 text-[11px] text-[#065F46]/85 line-clamp-2 leading-tight text-center">
                                {node.summary}
                              </p>
                            )}

                            <div className="mt-1.5 text-[11px] font-mono font-semibold text-[#047857] flex items-center justify-center gap-1">
                              <Clock className="w-3 h-3" />
                              <span>{formatTime(node.start_seconds)}</span>
                            </div>
                          </div>
                        )
                      })}
                    </React.Fragment>
                  )
                })}
              </>
            )}
          </div>
        )
      }}
    </CanvasShell>
  )
}
