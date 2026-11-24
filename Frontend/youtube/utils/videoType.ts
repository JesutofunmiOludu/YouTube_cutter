// Frontend/youtube/utils/videoType.ts
// Intelligent classification of video archetype and dynamic starter action pills

export type VideoArchetype = 'tutorial' | 'lecture' | 'interview' | 'comparative' | 'general'

export interface StarterPill {
  label: string
  prompt: string
  icon?: string
}

export const COMPARATIVE_PILLS: StarterPill[] = [
  {
    label: 'Compare Concepts',
    prompt: 'Compare how each video defines and approaches the core concepts',
    icon: 'Scale',
  },
  {
    label: 'Agreements & Contrasts',
    prompt: 'Where do the videos agree, and where do their perspectives diverge or conflict?',
    icon: 'GitCompare',
  },
  {
    label: 'Unified Synthesis',
    prompt: 'Synthesize a unified summary and actionable takeaways combining insights from all videos',
    icon: 'Layers',
  },
  {
    label: 'Depth Comparison',
    prompt: 'Which video covers the fundamental topics in more practical depth, and why?',
    icon: 'Target',
  },
]

export const TUTORIAL_PILLS: StarterPill[] = [
  {
    label: 'Explain Code Steps',
    prompt: 'Explain the key code implementations and technical steps shown in this video',
    icon: 'Code',
  },
  {
    label: 'Best Practices',
    prompt: 'What architectural best practices and conventions are recommended in this video?',
    icon: 'Wrench',
  },
  {
    label: 'Pitfalls to Avoid',
    prompt: 'What common errors, gotchas, or pitfalls does this video warn against?',
    icon: 'AlertTriangle',
  },
  {
    label: 'Extract Cheatsheet',
    prompt: 'Generate a step-by-step technical cheatsheet of all commands and key concepts',
    icon: 'FileText',
  },
]

export const LECTURE_PILLS: StarterPill[] = [
  {
    label: 'Core Thesis',
    prompt: "What is the speaker's central thesis and the fundamental problem they are addressing?",
    icon: 'Brain',
  },
  {
    label: 'Key Arguments & Analogies',
    prompt: 'Break down the primary logical arguments and analogies used to support the thesis',
    icon: 'Scale',
  },
  {
    label: 'Counterarguments Addressed',
    prompt: 'What objections, counterarguments, or opposing views does the speaker refute?',
    icon: 'Shield',
  },
  {
    label: 'Key Conclusions',
    prompt: 'Summarize the final conclusions and philosophical or practical implications',
    icon: 'Sparkles',
  },
]

export const INTERVIEW_PILLS: StarterPill[] = [
  {
    label: 'Speaker Perspectives',
    prompt: 'Summarize the key perspectives and stances shared by each participant',
    icon: 'Users',
  },
  {
    label: 'Memorable Quotes',
    prompt: 'What were the most striking or memorable quotes and insights from this discussion?',
    icon: 'Quote',
  },
  {
    label: 'Debated Questions',
    prompt: 'What unresolved questions, controversies, or debates were explored?',
    icon: 'HelpCircle',
  },
  {
    label: 'Actionable Advice',
    prompt: 'What practical advice or personal wisdom did the speakers share?',
    icon: 'Lightbulb',
  },
]

export const GENERAL_PILLS: StarterPill[] = [
  {
    label: 'Key Takeaways',
    prompt: 'Summarize the top key takeaways and main lessons from this video',
    icon: 'CheckCircle',
  },
  {
    label: 'Explain Simply',
    prompt: 'Explain the core topic in simple, beginner-friendly terms with an analogy',
    icon: 'HelpCircle',
  },
  {
    label: 'Action Points',
    prompt: 'What actionable steps or recommendations can be drawn from this video?',
    icon: 'CheckSquare',
  },
  {
    label: 'Detailed Breakdown',
    prompt: 'Break down each of the main segments and topics discussed in detail',
    icon: 'List',
  },
]

export interface VideoMetaLike {
  title?: string | null
  description?: string | null
  category?: string | null
}

export interface UserVideoLike {
  video?: VideoMetaLike | null
}

/**
 * Detects the archetype of a video using category codes, title, and description keywords.
 */
export function detectVideoType(userVideo?: UserVideoLike | null): VideoArchetype {
  if (!userVideo || !userVideo.video) return 'general'

  const video = userVideo.video
  const title = (video.title || '').toLowerCase()
  const desc = (video.description || '').toLowerCase()
  const category = (video.category || '').trim()

  // 1. Interview / Podcast / Discussion (high priority check on title & description)
  const interviewKeywords = [
    'podcast', 'interview', 'episode', 'talk with', 'conversation with', 'ft.', 'feat.',
    'roundtable', 'show', 'joe rogan', 'lex fridman', 'huberman',
  ]
  if (interviewKeywords.some((k) => title.includes(k) || desc.includes(k))) {
    return 'interview'
  }

  // 2. Coding / Tech / Tutorial patterns
  const tutorialKeywords = [
    'tutorial', 'full course', 'programming', 'code', 'coding', 'how to',
    'python', 'javascript', 'typescript', 'react', 'next.js', 'django', 'fastapi',
    'docker', 'kubernetes', 'aws', 'backend', 'frontend', 'developer', 'software engineer',
    'roadmap', 'guide', 'algorithm', 'data structures', 'css', 'html', 'sql', 'build a',
  ]
  if (category === '28' || tutorialKeywords.some((k) => title.includes(k) || desc.includes(k))) {
    return 'tutorial'
  }

  // 3. Lecture / Philosophy / Arguments / Sermons
  const lectureKeywords = [
    'mere christianity', 'moral law', 'lecture', 'philosophy', 'theology', 'sermon',
    'thesis', 'debate', 'argument', 'c.s. lewis', 'dr.', 'professor', 'speech',
    'symposium', 'conference', 'q&a session', 'question & answer', 'apologetics',
  ]
  if (lectureKeywords.some((k) => title.includes(k) || desc.includes(k))) {
    return 'lecture'
  }

  return 'general'
}

/**
 * Returns dynamic action pills tailored for the active chat scope.
 */
export function getStarterPillsForScope(
  scope: 'all' | string,
  userVideo?: UserVideoLike | null
): StarterPill[] {
  if (scope === 'all') {
    return COMPARATIVE_PILLS
  }

  const archetype = detectVideoType(userVideo)
  switch (archetype) {
    case 'tutorial':
      return TUTORIAL_PILLS
    case 'lecture':
      return LECTURE_PILLS
    case 'interview':
      return INTERVIEW_PILLS
    default:
      return GENERAL_PILLS
  }
}
