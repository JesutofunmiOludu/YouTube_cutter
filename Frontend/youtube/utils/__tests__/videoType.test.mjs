import { test } from 'node:test'
import assert from 'node:assert/strict'
import { detectVideoType, getStarterPillsForScope } from '../videoType.ts'

test('detectVideoType identifies tutorial videos from title/category', () => {
  const tutorialVideo = {
    video: {
      title: 'Python Full Course for Beginners - Learn Python in 12 Hours',
      description: 'Comprehensive Python programming tutorial covering syntax, functions, and OOP.',
      category: '28',
    }
  }
  assert.equal(detectVideoType(tutorialVideo), 'tutorial')
})

test('detectVideoType identifies lecture/philosophy videos from title/description', () => {
  const lectureVideo = {
    video: {
      title: 'Mere Christianity by C.S. Lewis | The Law of Human Nature',
      description: 'An analysis and lecture examining the moral law and human nature.',
      category: '27',
    }
  }
  assert.equal(detectVideoType(lectureVideo), 'lecture')
})

test('detectVideoType identifies interview/podcast videos', () => {
  const podcastVideo = {
    video: {
      title: 'The Joe Rogan Experience #2100 - Interview with Lex Fridman',
      description: 'Discussion and conversation about AI, physics, and philosophy.',
      category: '24',
    }
  }
  assert.equal(detectVideoType(podcastVideo), 'interview')
})

test('getStarterPillsForScope returns comparative pills when scope is all', () => {
  const pills = getStarterPillsForScope('all')
  assert.ok(pills.length >= 3)
  assert.ok(pills.some(p => p.prompt.toLowerCase().includes('compare') || p.prompt.toLowerCase().includes('both') || p.prompt.toLowerCase().includes('each video')))
})

test('getStarterPillsForScope returns domain-specific pills for tutorial', () => {
  const tutorialVideo = {
    video: {
      title: 'React 19 & Next.js Full Tutorial',
      description: 'Building modern web applications with React.',
    }
  }
  const pills = getStarterPillsForScope('some-id', tutorialVideo)
  assert.ok(pills.length >= 3)
  assert.ok(pills.some(p => p.prompt.toLowerCase().includes('code') || p.prompt.toLowerCase().includes('practice') || p.prompt.toLowerCase().includes('pitfall')))
})
