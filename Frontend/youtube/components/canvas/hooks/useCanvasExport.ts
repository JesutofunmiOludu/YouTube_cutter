// ============================================================
// useCanvasExport — hook for canvas PNG and Markdown export
// components/canvas/hooks/useCanvasExport.ts
// ============================================================

import { useCallback } from 'react'
import { useToast } from '@/components/ui/Toast'
import type { KnowledgeFormatPayload, UserVideo } from '@/types'

function formatTime(seconds: number): string {
  if (isNaN(seconds) || seconds < 0) return '00:00'
  const totalSeconds = Math.floor(seconds)
  const h = Math.floor(totalSeconds / 3600)
  const m = Math.floor((totalSeconds % 3600) / 60)
  const s = totalSeconds % 60
  if (h > 0) return `${h}:${m < 10 ? '0' : ''}${m}:${s < 10 ? '0' : ''}${s}`
  return `${m}:${s < 10 ? '0' : ''}${s}`
}

function sanitizeFilename(name: string): string {
  return (name || 'canvas')
    .replace(/[^a-z0-9]/gi, '_')
    .toLowerCase()
    .slice(0, 40)
}

function triggerDownload(url: string, filename: string) {
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  document.body.removeChild(a)
}

export function useCanvasExport(
  containerRef: React.RefObject<HTMLElement | null>,
  payload: KnowledgeFormatPayload | null | undefined,
  userVideo: UserVideo | null | undefined,
  formatName: string
) {
  const { toast } = useToast()

  // ── PNG Export ─────────────────────────────────────────────
  const exportPng = useCallback(async () => {
    if (!containerRef.current) return

    toast.info('Generating high-resolution PNG...')

    try {
      const { toBlob } = await import('html-to-image')
      const title = payload?.video_title || userVideo?.video?.title || 'canvas'

      const blob = await toBlob(containerRef.current as HTMLElement, {
        pixelRatio: 2,
        backgroundColor: '#FBFBFD',
        skipFonts: true,
        filter: (domNode) => {
          // Exclude floating overlays marked with data-html2canvas-ignore
          if (domNode instanceof HTMLElement) {
            return domNode.getAttribute('data-html2canvas-ignore') !== 'true'
          }
          return true
        },
      })

      if (!blob) {
        throw new Error('Blob generation returned null')
      }

      const url = URL.createObjectURL(blob)
      triggerDownload(url, `${sanitizeFilename(title)}-${formatName.toLowerCase()}.png`)
      URL.revokeObjectURL(url)
      toast.success('Canvas exported as PNG!')
    } catch (err) {
      console.error('[useCanvasExport] PNG export failed:', err)
      toast.error('Export failed. Please try again.')
    }
  }, [containerRef, payload, userVideo, formatName, toast])

  // ── Markdown Export ────────────────────────────────────────
  const exportMarkdown = useCallback(() => {
    if (!payload) return

    const title = payload.video_title || userVideo?.video?.title || 'Video'
    const channel = userVideo?.video?.channel_name || 'YouTube'
    const lines: string[] = []

    lines.push(`# ${formatName} Canvas — ${title}`)
    lines.push(`*Source: ${channel}*\n`)

    if (payload.central_theme) {
      lines.push(`## Central Theme\n> ${payload.central_theme}\n`)
    }

    if (payload.takeaways && payload.takeaways.length > 0) {
      lines.push(`## Key Takeaways`)
      payload.takeaways.forEach((t) => lines.push(`- **${t}**`))
      lines.push('')
    }

    if (payload.groups && payload.groups.length > 0) {
      payload.groups.forEach((grp) => {
        lines.push(`## ${grp.label}`)
        if (grp.summary) lines.push(`*${grp.summary}*\n`)
        const groupNodes = payload.nodes.filter((n) => n.group_id === grp.id)
        groupNodes.forEach((n, i) => {
          lines.push(`### ${i + 1}. ${n.title} (${formatTime(n.start_seconds)})`)
          lines.push(n.summary)
          if (n.sub_points && n.sub_points.length > 0) {
            n.sub_points.forEach((p) => lines.push(`- ${p}`))
          }
          if (n.relations && n.relations.length > 0) {
            lines.push(`\n*Links to: ${n.relations.map((r) => r.label).join(', ')}*`)
          }
          lines.push('')
        })
      })
    } else {
      lines.push(`## Concepts`)
      payload.nodes.forEach((n, i) => {
        lines.push(`### ${i + 1}. ${n.title} (${formatTime(n.start_seconds)})`)
        lines.push(n.summary)
        if (n.sub_points && n.sub_points.length > 0) {
          n.sub_points.forEach((p) => lines.push(`- ${p}`))
        }
        lines.push('')
      })
    }

    const md = lines.join('\n')
    const blob = new Blob([md], { type: 'text/markdown;charset=utf-8;' })
    const url = URL.createObjectURL(blob)
    triggerDownload(
      url,
      `${sanitizeFilename(title)}-${formatName.toLowerCase()}.md`
    )
    URL.revokeObjectURL(url)
    toast.success('Canvas notes exported as Markdown!')
  }, [payload, userVideo, formatName, toast])

  return { exportPng, exportMarkdown }
}
