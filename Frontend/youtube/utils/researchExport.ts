// Frontend/youtube/utils/researchExport.ts
// Formatter and exporter for Deep Research reports (comprehensive Markdown & Executive Print)
import type { ResearchSession } from '@/types'

/**
 * Builds a comprehensive Markdown document containing metadata, full report body,
 * and a complete cited sources bibliography.
 */
export function buildResearchMarkdown(session: ResearchSession): string {
  const parts: string[] = []

  // 1. Report Title
  const title = session.title || 'Deep Research Report'
  parts.push(`# ${title}\n`)

  // 2. Metadata Block
  const video = session.user_video?.video
  const videoTitle = video?.title || 'Video Topic'
  const channel = video?.channel_name ? ` | **Channel:** ${video.channel_name}` : ''
  const duration = video?.duration_seconds
    ? ` | **Duration:** ${Math.floor(video.duration_seconds / 60)}m ${video.duration_seconds % 60}s`
    : ''
  const exportDate = new Date().toLocaleDateString('en-US', {
    year: 'numeric',
    month: 'long',
    day: 'numeric',
  })
  const sourceCount = session.sources?.length ?? 0

  parts.push(`> **Source Video:** ${videoTitle}${channel}${duration}`)
  parts.push(`> **Generated:** ${exportDate} | **Cited Sources:** ${sourceCount} verified references\n`)
  parts.push('---\n')

  // 3. Executive Report Body
  if (session.report_content) {
    parts.push(session.report_content.trim())
    parts.push('\n')
  } else {
    parts.push('*No report content available.*\n')
  }

  // 4. Cited Sources & References Bibliography
  if (session.sources && session.sources.length > 0) {
    parts.push('---\n')
    parts.push('## 📚 Cited Sources & References\n')

    const sortedSources = [...session.sources].sort((a, b) => a.relevance_rank - b.relevance_rank)
    sortedSources.forEach((src, idx) => {
      const num = idx + 1
      const srcType = src.source_type ? ` *(${src.source_type.toUpperCase()})*` : ''
      parts.push(`${num}. **[${src.title || src.url}](${src.url})**${srcType}`)
      if (src.excerpt) {
        parts.push(`   > "${src.excerpt.trim()}"\n`)
      } else {
        parts.push('\n')
      }
    })
  }

  // 5. System Footer
  parts.push('---\n')
  parts.push('*Report synthesized by YouTube Cutter Deep Research Assistant.*')

  return parts.join('\n')
}

/**
 * Client-side file downloader for generated Markdown.
 */
export function downloadMarkdownFile(filename: string, content: string): void {
  if (typeof window === 'undefined') return
  const safeFilename = filename.endsWith('.md') ? filename : `${filename}.md`
  const blob = new Blob([content], { type: 'text/markdown;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = safeFilename
  document.body.appendChild(a)
  a.click()
  document.body.removeChild(a)
  URL.revokeObjectURL(url)
}

/**
 * Triggers standard browser print dialog for executive PDF or physical export.
 */
export function triggerPrintReport(): void {
  if (typeof window === 'undefined') return
  window.print()
}
