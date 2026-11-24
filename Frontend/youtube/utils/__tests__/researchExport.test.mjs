// Frontend/youtube/utils/__tests__/researchExport.test.mjs
import test from 'node:test'
import assert from 'node:assert/strict'
import { buildResearchMarkdown } from '../researchExport.ts'

test('buildResearchMarkdown generates full report with metadata, body, and sources', () => {
  const mockSession = {
    id: 'res-123',
    user_id: 'usr-456',
    title: 'The Epistemology of Moral Realism',
    report_content: '### Executive Summary\nMoral realism posits that objective moral facts exist independent of human perception.',
    status: 'completed',
    completed_at: '2026-11-24T10:00:00Z',
    created_at: '2026-11-24T09:30:00Z',
    updated_at: '2026-11-24T10:00:00Z',
    user_video: {
      id: 'uv-1',
      video: {
        id: 'v-1',
        youtube_id: 'abc123xyz',
        title: 'C.S. Lewis: Mere Christianity Lecture Series',
        channel_name: 'Philosophy Insights',
        duration_seconds: 3600,
      },
    },
    sources: [
      {
        id: 'src-1',
        research_session_id: 'res-123',
        source_type: 'web',
        title: 'Stanford Encyclopedia of Philosophy: Moral Realism',
        url: 'https://plato.stanford.edu/entries/moral-realism/',
        excerpt: 'Moral realism is the position that ethical sentences express propositions that refer to objective features of the world.',
        relevance_rank: 1,
        fetched_at: '2026-11-24T09:35:00Z',
      },
      {
        id: 'src-2',
        research_session_id: 'res-123',
        source_type: 'video',
        title: 'Lewis on the Moral Law',
        url: 'https://youtube.com/watch?v=abc123xyz',
        excerpt: 'The law of human nature is not a subjective social convention.',
        relevance_rank: 2,
        fetched_at: '2026-11-24T09:36:00Z',
      },
    ],
  }

  const markdown = buildResearchMarkdown(mockSession)

  // 1. Verify title
  assert.ok(markdown.includes('# The Epistemology of Moral Realism'), 'Should include report title')

  // 2. Verify metadata block
  assert.ok(markdown.includes('C.S. Lewis: Mere Christianity Lecture Series'), 'Should include video title')
  assert.ok(markdown.includes('Philosophy Insights'), 'Should include channel')
  assert.ok(markdown.includes('60m 0s'), 'Should format duration')
  assert.ok(markdown.includes('2 verified references'), 'Should include sources count')

  // 3. Verify report content
  assert.ok(markdown.includes('### Executive Summary'), 'Should include executive summary header')
  assert.ok(markdown.includes('objective moral facts exist'), 'Should include report body content')

  // 4. Verify cited sources bibliography
  assert.ok(markdown.includes('## 📚 Cited Sources & References'), 'Should include bibliography section')
  assert.ok(markdown.includes('[Stanford Encyclopedia of Philosophy: Moral Realism](https://plato.stanford.edu/entries/moral-realism/)'), 'Should link source 1')
  assert.ok(markdown.includes('*(WEB)*'), 'Should include source type')
  assert.ok(markdown.includes('Moral realism is the position that ethical sentences express propositions'), 'Should include excerpt')

  // 5. Verify footer
  assert.ok(markdown.includes('Report synthesized by YouTube Cutter Deep Research Assistant'), 'Should include attribution footer')
})

test('buildResearchMarkdown gracefully handles empty sources and minimal session', () => {
  const minimalSession = {
    id: 'res-999',
    user_id: 'usr-456',
    title: null,
    report_content: null,
    status: 'completed',
    completed_at: null,
    created_at: '2026-11-24T09:30:00Z',
    updated_at: '2026-11-24T10:00:00Z',
    user_video: null,
    sources: [],
  }

  const markdown = buildResearchMarkdown(minimalSession)

  assert.ok(markdown.includes('# Deep Research Report'), 'Default title when title is null')
  assert.ok(markdown.includes('Video Topic'), 'Default video topic when user_video is null')
  assert.ok(markdown.includes('*No report content available.*'), 'Fallback message when content is null')
  assert.ok(!markdown.includes('## 📚 Cited Sources & References'), 'Should not render sources header if empty')
})
