# Design Specification: Multi-Video Focus Switching, Dynamic Context Pills & Deep Research Export

## 1. Intent & The Why

When users work with multiple videos in a chat session:
1. **Focus & Alternation:** They need to switch between talking specifically to **Video A**, talking to **Video B**, or querying **All Videos** at once.
2. **Dynamic Context-Aware Quick Action Pills:** The starter pills and quick actions should not be generic. They must dynamically adapt based on the **video type** the user is currently looking at (e.g., Coding/Tutorial vs. Philosophy/Lecture vs. Podcast/Interview vs. Cross-Video Comparative Mode).
3. **Cross-Video Concept Breakdown:** When querying across videos, the user can ask: *"What does each video say about [Concept]?"* and receive a structured comparison with clear per-video attribution and timestamp links.
4. **Deep Research Report Export:** Export comprehensive research reports with complete metadata, structured body, and an appended **"Cited Sources & References"** bibliography, with support for both downloadable **Markdown (.md)** and executive **PDF / Print**.

---

## 2. Goals, Non-Goals & Anti-Goals

### Goals
- **Active Video Scope Selector:** In `ChatWindow`, provide a prominent scope toggle:
  - `🌐 All Videos (Synthesize & Compare)` (default when >1 video)
  - `🎬 [Video 1 Title]` (focus chat specifically on Video 1)
  - `🎬 [Video 2 Title]` (focus chat specifically on Video 2)
  - 1-click alternation between videos without losing conversation history.
- **Dynamic Quick Action Pills by Video Type:**
  - **Cross-Video Scope (`All Videos`):**
    - ⚖️ *Compare how each video defines a concept*
    - 🤝 *Where do the videos agree & disagree?*
    - 🧩 *Synthesize a unified summary of all videos*
    - 🎯 *Which video explains [topic] in more depth?*
  - **Coding / Tech / Tutorial Videos:**
    - 💡 *Explain code & implementation steps*
    - 🛠️ *Best practices & patterns mentioned*
    - ⚠️ *Common pitfalls or mistakes to avoid*
    - 📝 *Extract step-by-step cheatsheet*
  - **Lecture / Philosophy / Argument Videos:**
    - 🧠 *What is the speaker's core thesis?*
    - ⚖️ *Break down key arguments & analogies*
    - 🔍 *What objections does the speaker address?*
    - 💬 *Summarize key takeaways & conclusions*
  - **Podcast / Interview / Discussion Videos:**
    - 🎙️ *Summarize each speaker's perspective*
    - 📌 *Key memorable quotes & moments*
    - ❓ *What controversies or questions were debated?*
    - 💡 *Actionable advice shared*
  - **General / Other Videos:**
    - 📌 *Summarize key takeaways*
    - 💡 *Explain the main topic in simple terms*
    - 🎯 *Key action points or lessons*
    - 🔍 *Break down highlighted topics in detail*
- **Synchronized Drawer Context:** Clicking a video scope tab or chip immediately updates the video overview drawer, showing that video's thumbnail, duration, description, and chapter timestamps.
- **Clickable Attributed Seeking:** Clicking any timestamp (e.g. `[Video 1 @ 08:11]`) jumps to the correct video in the workspace.
- **Comprehensive Markdown Export:** Export research reports with title, video source details, generated date, and complete **Cited Sources Bibliography** with URLs and excerpts.
- **Clean PDF / Print Export:** One-click `@media print` layout that removes sidebar, docks, and buttons, formatting the research report into a clean executive PDF document.

### Non-Goals
- Embedding multiple simultaneous video players running at the same time in split-screens (causes audio overlap, CPU thrashing, and cramps screen space).
- Server-side PDF compilation binaries (e.g. WeasyPrint/wkhtmltopdf). Native client-side print-to-PDF is faster, zero-dependency, and cross-platform.

### Anti-Goals
- Generic, one-size-fits-all prompts that don't match the genre or domain of the video.
- Losing track of which video a point came from.

---

## 3. Approaches Considered & Selected

### 3.1 Scope Alternation & Focus Architecture
- **Approach A1 (Selected): Active Scope Selector with Backend Context Filtering**
  - UI has a scope selector: `All Videos` vs. `Video A` vs. `Video B`.
  - Frontend sends `focus_video_id` (or `null` for all) with each chat message.
  - Backend stores `focus_video_id` in message `metadata` JSON field (zero schema migration).
  - If `focus_video_id` is set: Gemini receives that specific video's transcript context and answers in that video's context.
  - If `focus_video_id` is null / all: Gemini receives all attached transcripts and formats comparative answers.

### 3.2 Dynamic Video Type Classification & Action Pills
- **Approach B1 (Selected): Client-Side Intelligent Archetype Classifier**
  - Function `detectVideoType(userVideo)` examines `video.category`, title, description, and cuts for signals:
    - Coding/Tech: keywords `code`, `full course`, `tutorial`, `programming`, `roadmap`, `python`, `react`, `django`, `css`, `api`, `guide`, category 28.
    - Lecture/Philosophy: keywords `lecture`, `mere christianity`, `moral law`, `philosophy`, `thesis`, `sermon`, `debate`, `argument`, `q&a`, category 27.
    - Interview/Podcast: keywords `podcast`, `interview`, `episode`, `talk with`, `ft.`, `conversation`.
  - Returns tailored starter pills matching the active video scope!
  - When `All Videos` is selected, switches to comparative pills.

### 3.3 Deep Research Report Export
- **Approach C1 (Selected): Dual Export (Comprehensive Markdown + Executive Print/PDF)**
  - Client-side Markdown builder assembling metadata, body, and sources table.
  - Dedicated print stylesheet hiding UI chrome and triggering `window.print()`.

---

## 4. Technical Architecture & Implementation Details

### 4.1 Backend Scope Filtering & Prompting (`Backend/chat/`)
1. **`Backend/chat/views.py` (`ChatMessageListCreateView`):**
   - Accept optional `focus_video_id` in `request.data`.
   - Store `{'focus_video_id': focus_video_id}` in `user_msg.metadata`.
   - Pass `focus_video_id` to `_generate_ai_reply(user_content, session, focus_video_id=focus_video_id)`.
2. **`Backend/chat/gemini_service.py`:**
   - In `generate_chat_reply(user_content, session, focus_video_id=None)`:
     - If `focus_video_id`: filter context to only that `UserVideo`. System prompt instructs:
       `"You are answering specifically about the video '{target_video.title}'. Answer strictly from its transcript."`
     - If `None` and `session.session_videos.count() > 1`:
       `"The user is analyzing multiple videos. When answering or comparing concepts across videos, structure your response clearly:
         1. Group findings by video under headers: '### 🎬 [Video Title]'.
         2. Include exact timestamps in format '[Video Title @ MM:SS]'.
         3. Conclude with '### ⚖️ Comparison & Synthesis' highlighting key contrasts or complementary points."`

### 4.2 Dynamic Action Pills & Scope Selector (`Frontend/youtube/components/chat/ChatWindow.tsx`)
1. **`detectVideoType(userVideo: UserVideo): VideoArchetype`** helper in `Frontend/youtube/utils/videoType.ts`.
2. **Dynamic Pills Generator:**
   - Evaluates active scope (`all` vs. specific video) and renders domain-specific pills.
   - Clicking a pill immediately inserts the prompt and sends or populates the input.
3. **Synchronized Overview Drawer:**
   - Tracks `selectedVideoIdx` based on active scope. Clicking a video tab immediately switches the drawer to that video's details and cuts.

### 4.3 Multi-Video Start Selector (`Frontend/youtube/pages/chat/[chatsessionId]/index.tsx`)
1. Checkboxes on library video cards when starting a chat.
2. Creates session and links all selected videos via `/api/chat/sessions/<id>/videos/`.

### 4.4 Research Report Export (`Frontend/youtube/utils/researchExport.ts` & `ResearchReport.tsx`)
1. `buildResearchMarkdown(session: ResearchSession): string` including metadata and sources bibliography.
2. Export menu in `ResearchReport.tsx`: "Download Markdown (.md)" & "Print / Save as PDF".

---

## 5. Verification & Testing

1. **Dynamic Pills by Video Type:**
   - Focus on "Mere Christianity" -> Verify pills show Philosophy/Lecture questions (Core thesis, Arguments & analogies, Objections).
   - Focus on "Python Full Course" -> Verify pills show Tutorial/Code questions (Implementation steps, Best practices, Pitfalls).
   - Focus on "All Videos" -> Verify pills show Comparative questions (Compare concepts, Agreements & disagreements).
2. **Focus Alternation:**
   - Alternating between Video 1, Video 2, and All Videos updates drawer, pills, and AI context.
3. **Research Export:**
   - Verify Markdown file includes metadata + full body + formatted sources bibliography.
   - Verify PDF print preview renders cleanly.
4. **Code Quality:**
   - `npx tsc --noEmit` exits with 0.
   - `uv run python manage.py check` exits with 0.
