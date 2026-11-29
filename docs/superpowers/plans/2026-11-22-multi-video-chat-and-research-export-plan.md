# Multi-Video Focus Switching, Dynamic Context Pills & Deep Research Export Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Enable multi-video comparative chat with active video focus switching, video-type-aware dynamic starter action pills, cross-video concept breakdown, and dual-format deep research report export (rich Markdown with cited sources bibliography + clean executive PDF/Print).

**Architecture:**
- **Frontend Chat Focus & Dynamic Pills:** Add a video archetype classifier (`videoType.ts`) to detect domain (Tutorial/Code, Lecture/Philosophy, Interview/Podcast, Comparative, General) and render context-specific quick action pills. Add an active video scope tab bar (`All Videos` vs. individual video) to `ChatWindow.tsx`, synchronizing the overview drawer with the active video and passing `focus_video_id` with messages.
- **Backend Context Isolation & Comparative Prompting:** Update `ChatMessageListCreateView` to accept `focus_video_id` in message payload and pass it to `gemini_service.py`. When set, Gemini isolates transcript context to that single video; when unset across multiple videos, Gemini formats comparative answers with `[Video Title @ MM:SS]` citations and structured sections (`### 🎬 Video 1`, `### 🎬 Video 2`, `### ⚖️ Comparison & Synthesis`).
- **Research Export:** Add `researchExport.ts` utility to build comprehensive Markdown files containing title, metadata, complete body, and full hyperlinked **Cited Sources** bibliography. Add a print stylesheet (`@media print`) and export dropdown menu in `ResearchReport.tsx` allowing one-click download of `.md` or native print to PDF.

**Tech Stack:** Next.js (React 18), TypeScript, Tailwind CSS, Lucide React, Django 6 (Python 3.12+), Google GenAI SDK (`google-genai`).

**Spec:** [docs/superpowers/specs/2026-11-20-multi-video-chat-and-research-export-design.md](file:///c:/Users/Laughter%20Oludu/Documents/GitHub/YouTube_cutter/docs/superpowers/specs/2026-11-20-multi-video-chat-and-research-export-design.md)

## Global Constraints

- No database schema migrations required (store `focus_video_id` inside `ChatMessage.metadata` JSON field).
- Zero TypeScript errors (`npx tsc --noEmit`).
- Zero Django check errors (`uv run python manage.py check`).
- Single-video chat workflows must remain 100% backward-compatible.
- Deep research source URLs, excerpts, and relevance ranks must never be dropped during export.
- Print / PDF export must be purely client-side via `@media print` and `window.print()` — no server-side Cairo/Pango or PDF rendering binaries.

## Review Focus

1. **Context isolation leak:** When focused on Video A, Gemini must not cite or hallucinate transcript content from Video B.
2. **Missing sources in export:** If a research session has 0 sources or only grounding chunks, `buildResearchMarkdown` must gracefully handle empty sources without throwing runtime errors.
3. **Print styling desync:** When calling `window.print()`, app sidebars, navigation bars, bottom docks, and action buttons must be hidden (`@media print { display: none !important; }`), showing only the clean report text.
4. **Invalid video ID in seek:** When clicking a timestamp citation `[Video Title @ MM:SS]`, the seek handler must correctly resolve the video UUID before navigating to the workspace, avoiding `404` errors.
5. **Staff/admin permission gate:** Ensure developers and staff users testing multi-video chat are not blocked by `plan_limit_reached` on local development environments.

---

### Task 1: Video Archetype Classifier & Dynamic Action Pills

**Files:**
- Create: `Frontend/youtube/utils/videoType.ts`
- Test: `Frontend/youtube/utils/__tests__/videoType.test.ts` (or node verification script)

**Interfaces:**
- Produces:
  ```typescript
  export type VideoArchetype = 'tutorial' | 'lecture' | 'interview' | 'comparative' | 'general'
  export function detectVideoType(userVideo?: UserVideo | null): VideoArchetype
  export function getStarterPillsForScope(
    scope: 'all' | string,
    userVideo?: UserVideo | null
  ): Array<{ label: string; prompt: string; icon: string }>
  ```

- [ ] **Step 1: Write test for video archetype classification**
  - Create test validating:
    - Coding/tech titles ("Python Full Course", "React Tutorial") -> `'tutorial'`
    - Philosophical/lecture titles ("Mere Christianity", "Sermon", "Moral Law") -> `'lecture'`
    - Interview/podcast titles ("Joe Rogan Episode", "Interview with") -> `'interview'`
    - Scope `'all'` -> returns comparative pills (`Compare how each video defines...`, `Where do the videos agree & disagree?`).

- [ ] **Step 2: Implement `detectVideoType` and `getStarterPillsForScope` in `Frontend/youtube/utils/videoType.ts`**
  - Inspect `video.category`, title, description, and cuts.
  - Return the 4 tailored quick action pills per archetype as specified in the design doc.

- [ ] **Step 3: Run typecheck and unit check to verify it passes**
  - Run: `cd Frontend/youtube; npx tsc --noEmit`
  - Expected: PASS

- [ ] **Step 4: Commit**
  - Run: `git add Frontend/youtube/utils/videoType.ts && git commit -m "feat(chat): add video archetype detector and dynamic action pills"`

---

### Task 2: Backend Focus Context Isolation & Comparative Prompting

**Files:**
- Modify: `Backend/chat/views.py:100-140`
- Modify: `Backend/chat/gemini_service.py:45-115, 170-205`
- Modify: `Backend/billing/services.py:58-75` (ensure staff/superuser bypasses premium check)

**Interfaces:**
- Consumes: `focus_video_id` from `request.data` in `ChatMessageListCreateView`.
- Produces: `generate_chat_reply(user_content, session, focus_video_id=None)` returning isolated single-video answer or structured comparative markdown with per-video headings and `[Video Title @ MM:SS]` citations.

- [ ] **Step 1: Update `UsageService.is_premium` in `Backend/billing/services.py`**
  - Ensure `user.is_staff or user.is_superuser` returns `True`, preventing developers/admins from being blocked on multi-video chat.

- [ ] **Step 2: Update `ChatMessageListCreateView` in `Backend/chat/views.py`**
  - Extract `focus_video_id = request.data.get('focus_video_id')`.
  - Store `metadata={'focus_video_id': focus_video_id}` on the created `ChatMessage`.
  - Pass `focus_video_id=focus_video_id` to `_generate_ai_reply`.

- [ ] **Step 3: Update `_build_video_context` & `generate_chat_reply` in `Backend/chat/gemini_service.py`**
  - In `generate_chat_reply(user_content, session, focus_video_id=None)`:
    - If `focus_video_id`: filter `session.session_videos` to match `user_video__id=focus_video_id`.
      - System instruction: `"You are answering specifically about the video '{target_video.title}'. Answer strictly from its transcript."`
    - If `focus_video_id is None` and `session.session_videos.count() > 1`:
      - Include all attached transcripts.
      - System instruction:
        `"The user is comparing multiple videos. When answering or comparing concepts across videos:
         1. Group findings by video under headers: '### 🎬 [Video Title]'.
         2. Include exact timestamps in format '[Video Title @ MM:SS]'.
         3. Conclude with '### ⚖️ Comparison & Synthesis' highlighting key contrasts, agreements, or complementary takeaways."`

- [ ] **Step 4: Verify backend check and chat endpoint response**
  - Run: `cd Backend; uv run python manage.py check`
  - Expected: System check identified no issues (0 silenced).

- [ ] **Step 5: Commit**
  - Run: `git add Backend/chat/views.py Backend/chat/gemini_service.py Backend/billing/services.py && git commit -m "feat(chat): add focus_video_id context filtering and structured comparative prompting"`

---

### Task 3: Multi-Video Start Selector on Chat Start Screen

**Files:**
- Modify: `Frontend/youtube/pages/chat/[chatsessionId]/index.tsx:100-380`

**Interfaces:**
- Produces: Multi-select state `selectedVideoIds: Set<string>`, batch session creation `handleStartComparativeChat(videoIds: string[])`.

- [ ] **Step 1: Add selection state to `ChatPage` in `[chatsessionId]/index.tsx`**
  - Add `const [selectedVideoIds, setSelectedVideoIds] = useState<Set<string>>(new Set())`.
  - Add `toggleVideoSelection(id: string)`: toggles ID in set.

- [ ] **Step 2: Update library video cards on start canvas (`!sessionId`)**
  - Add a selection checkbox / radio indicator on each video card:
    - If 0 or 1 selected: Clicking card selects/starts single chat.
    - Checkbox toggle allows selecting 2 or more videos.
  - When `selectedVideoIds.size >= 2`:
    - Display floating bottom action bar or prominent header button:
      `"Start Comparative Chat (${selectedVideoIds.size} Videos)"` with `Sparkles` icon.

- [ ] **Step 3: Implement `handleStartComparativeChat`**
  - Calls `POST /api/chat/sessions/` with title `Comparative Chat: [Video 1 Title] & [Video 2 Title]`.
  - Sequentially posts each selected video ID to `/api/chat/sessions/${newSession.id}/videos/`.
  - Navigates to `/chat/${newSession.id}`.

- [ ] **Step 4: Verify frontend typecheck**
  - Run: `cd Frontend/youtube; npx tsc --noEmit`
  - Expected: PASS

- [ ] **Step 5: Commit**
  - Run: `git add Frontend/youtube/pages/chat/[chatsessionId]/index.tsx && git commit -m "feat(chat): add multi-video library selection on start canvas"`

---

### Task 4: Active Scope Selector & Dynamic Action Pills in Chat Window

**Files:**
- Modify: `Frontend/youtube/components/chat/ChatWindow.tsx:1-450`

**Interfaces:**
- Consumes: `getStarterPillsForScope` and `detectVideoType` from `Frontend/youtube/utils/videoType.ts`.
- Produces: Scope switching (`activeScope: 'all' | string`), updated `onSendMessage(content, focusVideoId)`.

- [ ] **Step 1: Add active scope state to `ChatWindow.tsx`**
  - Add `const [activeScope, setActiveScope] = useState<'all' | string>('all')`.
  - When `session.videos.length <= 1`, default `activeScope` to the single video ID.
  - When `session.videos.length > 1`, default `activeScope` to `'all'`.

- [ ] **Step 2: Render Scope Selector Bar in `ChatWindow` Header**
  - If `videos.length > 1`:
    - Render a horizontal scrollable tab strip:
      - `[🌐 All Videos (${videos.length})]`
      - For each video: `[🎬 ${video.title}]` (with video thumbnail avatar, active highlight border, and remove button).
    - Clicking a video tab:
      - Sets `setActiveScope(video.id)`.
      - Automatically sets `setSelectedVideoIdx` so the Overview Drawer immediately displays that video's description, duration, and chapters.
    - Clicking `🌐 All Videos`:
      - Sets `setActiveScope('all')`.

- [ ] **Step 3: Render Dynamic Context-Aware Action Pills**
  - Replace static `STARTER_PROMPTS` with `getStarterPillsForScope(activeScope, currentVideo)`.
  - When pills are clicked, immediately populate/send the query with the active scope context.

- [ ] **Step 4: Pass `focus_video_id` in `handleSend`**
  - Update `onSendMessage` signature to accept `(content: string, focusVideoId?: string | null) => void`.
  - Pass `activeScope === 'all' ? null : activeScope`.

- [ ] **Step 5: Update `handleSeek` for attributed multi-video timestamps**
  - Parse video title or ID from timestamp citation if present, and open the corresponding video in the workspace.

- [ ] **Step 6: Verify frontend typecheck**
  - Run: `cd Frontend/youtube; npx tsc --noEmit`
  - Expected: PASS

- [ ] **Step 7: Commit**
  - Run: `git add Frontend/youtube/components/chat/ChatWindow.tsx Frontend/youtube/pages/chat/[chatsessionId]/index.tsx && git commit -m "feat(chat): add scope selector bar and dynamic action pills by video archetype"`

---

### Task 5: Deep Research Complete Markdown & Executive Print/PDF Export

**Files:**
- Create: `Frontend/youtube/utils/researchExport.ts`
- Modify: `Frontend/youtube/components/research/ResearchReport.tsx:290-360`
- Modify: `Frontend/youtube/pages/research/[sessionId]/index.tsx:615-645, 870-890`

**Interfaces:**
- Produces: `buildResearchMarkdown(session: ResearchSession): string`, `triggerPrintReport(): void`.

- [ ] **Step 1: Implement `buildResearchMarkdown` in `Frontend/youtube/utils/researchExport.ts`**
  - Assembles:
    1. Header: `# {session.title}`
    2. Metadata block: Video title, channel, duration, generated date, total sources count.
    3. Full report content (`session.report_content`).
    4. Formatted **Cited Sources & References** section:
       ```markdown
       ---
       ## Cited Sources & References
       1. [{source.title}]({source.url}) — *{source.source_type}*
          > {source.excerpt}
       ```
    5. Footer with generator attribution.
  - Implements `downloadFile(content: string, filename: string, mimeType: string)`.

- [ ] **Step 2: Add Export Dropdown Menu in `ResearchReport.tsx`**
  - Replace single export button with an Action Menu / Dropdown:
    - **"Download Markdown (.md)"** &rarr; downloads comprehensive Markdown.
    - **"Print / Save as PDF"** &rarr; triggers `window.print()`.

- [ ] **Step 3: Add `@media print` CSS utility for executive print styling**
  - Add print style rules:
    ```css
    @media print {
      aside, nav, header, button, .command-dock, .no-print {
        display: none !important;
      }
      body, main, .print-container {
        background: white !important;
        color: black !important;
        overflow: visible !important;
        padding: 0 !important;
        margin: 0 !important;
      }
      a {
        text-decoration: underline !important;
        color: #1a56db !important;
      }
    }
    ```

- [ ] **Step 4: Verify Markdown download & print output**
  - Verify exported Markdown contains metadata, body, and all sources.
  - Verify print dialog produces clean executive document.

- [ ] **Step 5: Verify types and linting**
  - Run: `cd Frontend/youtube; npx tsc --noEmit` and `cd Backend; uv run python manage.py check`
  - Expected: PASS

- [ ] **Step 6: Commit**
  - Run: `git add Frontend/youtube/utils/researchExport.ts Frontend/youtube/components/research/ResearchReport.tsx Frontend/youtube/pages/research/[sessionId]/index.tsx && git commit -m "feat(research): add comprehensive markdown and executive print/pdf export"`

---

## Self-Review Checklist

- **Spec Coverage:**
  - Active video focus switching: Covered in Task 2 & Task 4.
  - Video-type-aware dynamic action pills: Covered in Task 1 & Task 4.
  - Cross-video concept breakdown: Covered in Task 2 & Task 4.
  - Synchronized video overview drawer: Covered in Task 4.
  - Multi-video start selector: Covered in Task 3.
  - Deep research rich markdown export: Covered in Task 5.
  - Deep research print/PDF export: Covered in Task 5.
- **Type Consistency:** Method signatures in Task 1 (`getStarterPillsForScope`), Task 2 (`focus_video_id`), Task 4 (`activeScope`), and Task 5 (`buildResearchMarkdown`) match across all tasks.
- **Review Focus Coverage:** Context isolation leaks, empty sources handling, print CSS isolation, seek URL resolution, and staff permission bypass are all explicitly addressed in the tasks.
