(() => {
  "use strict";

  const STORAGE_KEYS = {
    RECENT_QUIZZES: "recent_quizzes",
    UI_PREFERENCES: "ui_preferences",
    GEMINI_KEY: "lecturequiz_gemini_api_key",
  };

  const SAMPLE_NOTES = `# Linear Momentum, Impulse & Algorithmic Complexity

Impulse $J$ equals force multiplied by time interval: $J = F \\Delta t$.
Calculate impulse $J$ when $F = 12 N$ acts for $\\Delta t = 0.5 s$, yielding $6.0 N·s$.

Conservation of Linear Momentum states that the total momentum $p = m v$ of an isolated system remains constant when net external impulse is zero.

\`\`\`python
def binary_search(arr, target):
    lo, hi = 0, len(arr) - 1
    while lo <= hi:
        mid = (lo + hi) // 2
        if arr[mid] == target:
            return mid
        elif arr[mid] < target:
            lo = mid + 1
        else:
            hi = mid - 1
    return -1
\`\`\`

Binary search runs in O(log n) worst-case time complexity because the search space halves on each iteration.
By contrast, linear scan requires O(n) time in the worst case when the target element is absent or at the end of the array.`;

  const state = {
    stage: "input", // "input" | "settings" | "player" | "results"
    inputTab: "youtube", // "youtube" | "text"
    sourceType: "youtube", // "youtube" | "text"
    lecture: null, // LectureFetchResponse
    pastedTitle: "",
    pastedText: "",
    manualRanges: [], // [{ id, startStr, endStr }]
    questionCount: 10,
    difficulty: "balanced",
    quiz: null, // QuizGenerateResponse
    mode: "practice", // "practice" | "exam"
    currentIndex: 0,
    answers: {}, // { [questionId]: "A"|"B"|"C"|"D" }
    quizFinished: false,
    stopwatchSeconds: 0,
    stopwatchTimerId: null,
    reviewVisible: true,
    fetchAbortController: null,
    progressPollId: null,
    preferences: {
      theme: "light",
      stopwatchEnabledInExam: true,
    },
  };

  // DOM helpers
  const $ = (id) => document.getElementById(id);

  const els = {
    logoResetBtn: $("logoResetBtn"),
    aiKeyBtn: $("aiKeyBtn"),
    aiKeyLabel: $("aiKeyLabel"),
    recentQuizzesBtn: $("recentQuizzesBtn"),
    recentCountBadge: $("recentCountBadge"),
    themeToggleBtn: $("themeToggleBtn"),
    sunIcon: $("sunIcon"),
    moonIcon: $("moonIcon"),

    workflowStrip: $("workflowStrip"),
    stageInput: $("stageInput"),
    stageSettings: $("stageSettings"),
    stagePlayer: $("stagePlayer"),
    stageResults: $("stageResults"),

    tabYoutubeBtn: $("tabYoutubeBtn"),
    tabTextBtn: $("tabTextBtn"),
    panelYoutube: $("panelYoutube"),
    panelText: $("panelText"),

    youtubeUrlInput: $("youtubeUrlInput"),
    fetchVideoBtn: $("fetchVideoBtn"),
    fetchProgressBox: $("fetchProgressBox"),
    fetchStepTitle: $("fetchStepTitle"),
    fetchStepMessage: $("fetchStepMessage"),
    cancelFetchBtn: $("cancelFetchBtn"),
    fetchErrorBox: $("fetchErrorBox"),
    fetchErrorTitle: $("fetchErrorTitle"),
    fetchErrorMessage: $("fetchErrorMessage"),
    switchToPasteFromErrorBtn: $("switchToPasteFromErrorBtn"),
    tryAnotherVideoBtn: $("tryAnotherVideoBtn"),

    pastedTitleInput: $("pastedTitleInput"),
    pastedTextInput: $("pastedTextInput"),
    loadSampleNotesBtn: $("loadSampleNotesBtn"),
    pastedStats: $("pastedStats"),
    continueFromTextBtn: $("continueFromTextBtn"),
    textErrorBox: $("textErrorBox"),
    textErrorMessage: $("textErrorMessage"),

    backToInputBtn: $("backToInputBtn"),
    languageBadge: $("languageBadge"),
    sourceBadge: $("sourceBadge"),
    previewTitle: $("previewTitle"),
    previewMeta: $("previewMeta"),
    previewSnippet: $("previewSnippet"),
    sectionsBlock: $("sectionsBlock"),
    chapterList: $("chapterList"),
    selectAllChaptersBtn: $("selectAllChaptersBtn"),
    clearChaptersBtn: $("clearChaptersBtn"),
    manualRangeBlock: $("manualRangeBlock"),
    manualRangeList: $("manualRangeList"),
    addTimeRangeBtn: $("addTimeRangeBtn"),

    countPresetRow: $("countPresetRow"),
    customCountInput: $("customCountInput"),
    countValidationMsg: $("countValidationMsg"),
    difficultySelect: $("difficultySelect"),
    examStopwatchToggle: $("examStopwatchToggle"),
    generateErrorBox: $("generateErrorBox"),
    generateErrorMessage: $("generateErrorMessage"),
    startPracticeBtn: $("startPracticeBtn"),
    startExamBtn: $("startExamBtn"),
    generatingOverlay: $("generatingOverlay"),

    playerModeBadge: $("playerModeBadge"),
    playerProgressText: $("playerProgressText"),
    examStopwatchDisplay: $("examStopwatchDisplay"),
    quitQuizBtn: $("quitQuizBtn"),
    playerProgressBar: $("playerProgressBar"),
    questionNavDots: $("questionNavDots"),
    questionStem: $("questionStem"),
    questionCodeWrap: $("questionCodeWrap"),
    questionCodeLang: $("questionCodeLang"),
    questionCodeBlock: $("questionCodeBlock"),
    optionsList: $("optionsList"),
    practiceFeedbackBox: $("practiceFeedbackBox"),
    feedbackVerdict: $("feedbackVerdict"),
    feedbackTimestampLink: $("feedbackTimestampLink"),
    feedbackExplanation: $("feedbackExplanation"),
    prevQuestionBtn: $("prevQuestionBtn"),
    nextQuestionBtn: $("nextQuestionBtn"),
    nextBtnLabel: $("nextBtnLabel"),

    resultPercentage: $("resultPercentage"),
    resultFraction: $("resultFraction"),
    resultHeadline: $("resultHeadline"),
    resultSubline: $("resultSubline"),
    toggleReviewBtn: $("toggleReviewBtn"),
    retryQuizBtn: $("retryQuizBtn"),
    createNewQuizBtn: $("createNewQuizBtn"),
    copyPlainBtn: $("copyPlainBtn"),
    copyMarkdownBtn: $("copyMarkdownBtn"),
    copyConfirmBadge: $("copyConfirmBadge"),
    reviewContainer: $("reviewContainer"),

    recentDrawerBackdrop: $("recentDrawerBackdrop"),
    recentDrawer: $("recentDrawer"),
    recentQuizList: $("recentQuizList"),
    clearHistoryBtn: $("clearHistoryBtn"),
    closeRecentBtn: $("closeRecentBtn"),

    aiKeyModalBackdrop: $("aiKeyModalBackdrop"),
    closeAiKeyModalBtn: $("closeAiKeyModalBtn"),
    geminiKeyInput: $("geminiKeyInput"),
    clearGeminiKeyBtn: $("clearGeminiKeyBtn"),
    saveGeminiKeyBtn: $("saveGeminiKeyBtn"),

    reportIssueBtn: $("reportIssueBtn"),
    feedbackModalBackdrop: $("feedbackModalBackdrop"),
    closeFeedbackModalBtn: $("closeFeedbackModalBtn"),
    feedbackMessageInput: $("feedbackMessageInput"),
    copyFeedbackBtn: $("copyFeedbackBtn"),
    feedbackSavedToast: $("feedbackSavedToast"),
  };

  // --- Safe Escaping & Rich Math/Code Rendering ---

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function renderMathAndFormatting(rawText) {
    const text = String(rawText ?? "");
    // Extract math segments before escaping prose so KaTeX receives clean LaTeX
    const tokens = [];
    const regex = /\$\$([\s\S]+?)\$\$|\$([^$\n]+?)\$/g;
    let lastIndex = 0;
    let match;

    while ((match = regex.exec(text)) !== null) {
      if (match.index > lastIndex) {
        tokens.push({ type: "text", value: text.slice(lastIndex, match.index) });
      }
      if (match[1] !== undefined) {
        tokens.push({ type: "math", display: true, value: match[1] });
      } else {
        tokens.push({ type: "math", display: false, value: match[2] });
      }
      lastIndex = regex.lastIndex;
    }
    if (lastIndex < text.length) {
      tokens.push({ type: "text", value: text.slice(lastIndex) });
    }

    return tokens
      .map((tok) => {
        if (tok.type === "math") {
          if (window.katex && typeof window.katex.renderToString === "function") {
            try {
              return window.katex.renderToString(tok.value, {
                displayMode: tok.display,
                throwOnError: false,
                strict: false,
              });
            } catch {
              return `<code>${escapeHtml(tok.value)}</code>`;
            }
          }
          return `<code>${escapeHtml(tok.value)}</code>`;
        }
        // Safe HTML escaping + minimal **bold** and `code` formatting
        let safe = escapeHtml(tok.value);
        safe = safe.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>");
        safe = safe.replace(/`([^`\n]+)`/g, "<code>$1</code>");
        return safe;
      })
      .join("");
  }

  function highlightCodeElement(el, language, codeText) {
    el.className = language ? `language-${language}` : "";
    el.textContent = codeText;
    if (window.hljs && typeof window.hljs.highlightElement === "function") {
      try {
        window.hljs.highlightElement(el);
      } catch {
        // Leave plain escaped textContent if language isn't registered
      }
    }
  }

  function formatDuration(seconds) {
    const total = Math.max(0, Math.floor(seconds || 0));
    const h = Math.floor(total / 3600);
    const m = Math.floor((total % 3600) / 60);
    const s = total % 60;
    if (h > 0) {
      return `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
    }
    return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
  }

  function parseTimeInput(str) {
    const clean = String(str || "").trim();
    if (!clean) return null;
    if (/^\d+$/.test(clean)) return parseInt(clean, 10);
    const parts = clean.split(":").map((p) => p.trim());
    if (parts.some((p) => !/^\d+$/.test(p))) return null;
    if (parts.length === 2) {
      return parseInt(parts[0], 10) * 60 + parseInt(parts[1], 10);
    }
    if (parts.length === 3) {
      return parseInt(parts[0], 10) * 3600 + parseInt(parts[1], 10) * 60 + parseInt(parts[2], 10);
    }
    return null;
  }

  function buildYoutubeTimestampUrl(baseUrl, sec) {
    if (!baseUrl || sec === null || sec === undefined) return "#";
    try {
      const u = new URL(baseUrl);
      u.searchParams.set("t", `${Math.max(0, Math.floor(sec))}s`);
      return u.toString();
    } catch {
      return `${baseUrl}&t=${Math.max(0, Math.floor(sec))}s`;
    }
  }

  // --- Local Storage Persistence ---

  function loadPreferences() {
    try {
      const raw = localStorage.getItem(STORAGE_KEYS.UI_PREFERENCES);
      if (raw) {
        const parsed = JSON.parse(raw);
        if (parsed.theme === "dark" || parsed.theme === "light") {
          state.preferences.theme = parsed.theme;
        }
        if (typeof parsed.stopwatchEnabledInExam === "boolean") {
          state.preferences.stopwatchEnabledInExam = parsed.stopwatchEnabledInExam;
        }
      }
    } catch {
      // ignore corrupted storage
    }
    applyTheme(state.preferences.theme);
    els.examStopwatchToggle.checked = state.preferences.stopwatchEnabledInExam;
  }

  function savePreferences() {
    try {
      localStorage.setItem(STORAGE_KEYS.UI_PREFERENCES, JSON.stringify(state.preferences));
    } catch {
      // ignore quota errors
    }
  }

  function applyTheme(theme) {
    document.documentElement.setAttribute("data-theme", theme);
    const isDark = theme === "dark";
    els.sunIcon.classList.toggle("hidden", !isDark);
    els.moonIcon.classList.toggle("hidden", isDark);
    const hlLight = $("hljs-light-theme");
    const hlDark = $("hljs-dark-theme");
    if (hlLight && hlDark) {
      hlLight.disabled = isDark;
      hlDark.disabled = !isDark;
    }
  }

  function getGeminiKey() {
    try {
      return (localStorage.getItem(STORAGE_KEYS.GEMINI_KEY) || "").trim();
    } catch {
      return "";
    }
  }

  function updateAiKeyBadge() {
    const hasKey = Boolean(getGeminiKey());
    els.aiKeyBtn.classList.toggle("active-key", hasKey);
    els.aiKeyLabel.textContent = hasKey ? "AI Key Active" : "AI Key";
  }

  function loadRecentQuizzes() {
    try {
      const raw = localStorage.getItem(STORAGE_KEYS.RECENT_QUIZZES);
      const parsed = raw ? JSON.parse(raw) : [];
      return Array.isArray(parsed) ? parsed : [];
    } catch {
      return [];
    }
  }

  function saveRecentQuizzes(list) {
    try {
      localStorage.setItem(STORAGE_KEYS.RECENT_QUIZZES, JSON.stringify(list.slice(0, 25)));
    } catch {
      // ignore quota errors
    }
    renderRecentBadge();
  }

  function upsertRecentQuiz(record) {
    const list = loadRecentQuizzes().filter((item) => item.id !== record.id);
    list.unshift(record);
    saveRecentQuizzes(list);
  }

  function renderRecentBadge() {
    const count = loadRecentQuizzes().length;
    els.recentCountBadge.textContent = String(count);
    els.recentCountBadge.classList.toggle("hidden", count === 0);
  }

  // --- Stage Navigation & Exit Protection ---

  function isQuizActive() {
    return state.stage === "player" && !state.quizFinished;
  }

  window.addEventListener("beforeunload", (event) => {
    if (isQuizActive()) {
      event.preventDefault();
      event.returnValue = "";
    }
  });

  function setStage(stage) {
    state.stage = stage;
    els.stageInput.classList.toggle("hidden", stage !== "input");
    els.stageSettings.classList.toggle("hidden", stage !== "settings");
    els.stagePlayer.classList.toggle("hidden", stage !== "player");
    els.stageResults.classList.toggle("hidden", stage !== "results");

    const stepMap = { input: 1, settings: 2, player: 3, results: 3 };
    const currentStep = stepMap[stage] || 1;
    els.workflowStrip.querySelectorAll(".step-pill").forEach((pill) => {
      const s = Number(pill.dataset.step);
      pill.classList.toggle("active", s === currentStep);
      pill.classList.toggle("completed", s < currentStep);
    });
  }

  function stopStopwatch() {
    if (state.stopwatchTimerId !== null) {
      clearInterval(state.stopwatchTimerId);
      state.stopwatchTimerId = null;
    }
  }

  function resetToHome() {
    if (isQuizActive()) {
      const ok = window.confirm("You have a quiz in progress. Leave and start over?");
      if (!ok) return;
    }
    stopStopwatch();
    state.quiz = null;
    state.answers = {};
    state.quizFinished = false;
    setStage("input");
  }

  // --- Stage 1: Input & Fetch ---

  function switchInputTab(tab) {
    state.inputTab = tab;
    const isYt = tab === "youtube";
    els.tabYoutubeBtn.classList.toggle("active", isYt);
    els.tabYoutubeBtn.setAttribute("aria-selected", String(isYt));
    els.tabTextBtn.classList.toggle("active", !isYt);
    els.tabTextBtn.setAttribute("aria-selected", String(!isYt));
    els.panelYoutube.classList.toggle("hidden", !isYt);
    els.panelText.classList.toggle("hidden", isYt);
  }

  function updatePastedStats() {
    const val = els.pastedTextInput.value || "";
    const words = val.trim() ? val.trim().split(/\s+/).length : 0;
    els.pastedStats.textContent = `${words} words · ${val.length} characters`;
  }

  function setMiniProgress(stepName) {
    const order = ["metadata", "captions", "audio_fallback", "transcribing_audio", "speech_check", "translating", "ready"];
    const idx = order.indexOf(stepName);
    els.fetchProgressBox.querySelectorAll(".mini-step").forEach((el) => {
      const target = el.dataset.mini;
      const tIdx = order.indexOf(target);
      el.classList.remove("active", "done");
      if (stepName === "ready" || (idx > -1 && tIdx < idx)) {
        el.classList.add("done");
      } else if (
        target === stepName ||
        (target === "captions" && (stepName === "audio_fallback" || stepName === "transcribing_audio")) ||
        (target === "speech_check" && stepName === "translating")
      ) {
        el.classList.add("active");
      }
    });
  }

  function stopProgressPolling() {
    if (state.progressPollId !== null) {
      clearInterval(state.progressPollId);
      state.progressPollId = null;
    }
  }

  function cancelFetchAndSwitchToPaste() {
    if (state.fetchAbortController) {
      state.fetchAbortController.abort();
      state.fetchAbortController = null;
    }
    stopProgressPolling();
    els.fetchProgressBox.classList.add("hidden");
    els.fetchVideoBtn.disabled = false;
    switchInputTab("text");
    els.pastedTextInput.focus();
  }

  async function handleFetchVideo() {
    const url = els.youtubeUrlInput.value.trim();
    els.fetchErrorBox.classList.add("hidden");

    if (!url) {
      els.fetchErrorTitle.textContent = "YouTube URL required";
      els.fetchErrorMessage.textContent = "Please paste a YouTube lecture link first.";
      els.fetchErrorBox.classList.remove("hidden");
      return;
    }

    const requestId = `req_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
    const controller = new AbortController();
    state.fetchAbortController = controller;

    els.fetchVideoBtn.disabled = true;
    els.fetchProgressBox.classList.remove("hidden");
    els.fetchStepTitle.textContent = "Fetching lecture...";
    els.fetchStepMessage.textContent = "Validating YouTube link and loading chapters...";
    setMiniProgress("metadata");

    state.progressPollId = setInterval(async () => {
      try {
        const res = await fetch(`/api/lecture/progress/${encodeURIComponent(requestId)}`);
        if (!res.ok) return;
        const info = await res.json();
        if (info && info.message) {
          els.fetchStepMessage.textContent = info.message;
          setMiniProgress(info.step);
        }
      } catch {
        // ignore transient poll errors
      }
    }, 450);

    try {
      const headers = { "Content-Type": "application/json" };
      const key = getGeminiKey();
      if (key) headers["X-Gemini-Api-Key"] = key;

      const resp = await fetch("/api/lecture/fetch", {
        method: "POST",
        headers,
        body: JSON.stringify({ youtubeUrl: url, requestId }),
        signal: controller.signal,
      });

      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        const isLowSpeech = resp.status === 422 && data.reason === "low_or_no_speech";
        els.fetchErrorTitle.textContent = isLowSpeech
          ? "Little or no spoken lecture detected"
          : "Could not fetch spoken transcript";
        els.fetchErrorMessage.textContent =
          data.message || "Please try another video or paste your lecture notes instead.";
        els.fetchErrorBox.classList.remove("hidden");
        return;
      }

      state.sourceType = "youtube";
      state.lecture = data;
      state.manualRanges = [];
      renderSettingsStage();
      setStage("settings");
    } catch (err) {
      if (err && err.name === "AbortError") {
        return;
      }
      els.fetchErrorTitle.textContent = "Network error while fetching video";
      els.fetchErrorMessage.textContent =
        "The request failed or timed out. You can try again or paste your lecture notes instead.";
      els.fetchErrorBox.classList.remove("hidden");
    } finally {
      stopProgressPolling();
      state.fetchAbortController = null;
      els.fetchProgressBox.classList.add("hidden");
      els.fetchVideoBtn.disabled = false;
    }
  }

  function handleContinueFromText() {
    els.textErrorBox.classList.add("hidden");
    const raw = els.pastedTextInput.value.trim();
    if (raw.length < 25) {
      els.textErrorMessage.textContent =
        "Please paste at least 25 characters of lecture notes or transcript text.";
      els.textErrorBox.classList.remove("hidden");
      return;
    }
    state.sourceType = "text";
    state.pastedText = raw;
    state.pastedTitle = els.pastedTitleInput.value.trim();
    state.lecture = null;
    state.manualRanges = [];
    renderSettingsStage();
    setStage("settings");
  }

  // --- Stage 2: Preview & Settings ---

  function extractTextSections(text) {
    const blocks = text.split(/\n\s*\n/).map((b) => b.trim()).filter(Boolean);
    const headings = [];
    blocks.forEach((b, idx) => {
      const firstLine = b.split("\n")[0].trim();
      if (firstLine.startsWith("#")) {
        headings.push({
          id: `sec_${idx + 1}`,
          title: firstLine.replace(/^#+\s*/, ""),
          startSec: idx,
          endSec: idx,
        });
      }
    });
    return headings;
  }

  function renderSettingsStage() {
    els.generateErrorBox.classList.add("hidden");
    els.generatingOverlay.classList.add("hidden");

    if (state.sourceType === "youtube" && state.lecture) {
      const lec = state.lecture;
      if (els.languageBadge) {
        const srcLang = (lec.detectedLanguage || "").trim();
        els.languageBadge.textContent =
          srcLang && !srcLang.toLowerCase().startsWith("en")
            ? `Source: ${srcLang.toUpperCase()} → Quiz: English`
            : "Language: English";
      }
      els.sourceBadge.textContent =
        lec.transcriptionSource === "audio_fallback"
          ? "Audio Transcription Fallback"
          : "YouTube Captions";
      els.previewTitle.textContent = lec.title;
      const parts = [];
      if (lec.channel) parts.push(lec.channel);
      if (lec.durationSeconds) parts.push(`Duration ${formatDuration(lec.durationSeconds)}`);
      if (lec.wordCount) parts.push(`${lec.wordCount.toLocaleString()} spoken words`);
      els.previewMeta.textContent = parts.join(" · ");
      els.previewSnippet.textContent = lec.transcriptPreview || "Transcript loaded.";

      els.sectionsBlock.classList.remove("hidden");
      els.manualRangeBlock.classList.remove("hidden");
      renderChapterCheckboxes(lec.chapters || []);
      renderManualRanges();
    } else {
      const raw = state.pastedText;
      const words = raw.split(/\s+/).filter(Boolean).length;
      const derivedTitle =
        state.pastedTitle ||
        raw.split("\n")[0].replace(/^#+\s*/, "").slice(0, 75) ||
        "Study Notes Quiz";
      els.sourceBadge.textContent = "Pasted Notes / Transcript";
      if (els.languageBadge) {
        els.languageBadge.textContent = "Language: English";
      }
      els.previewTitle.textContent = derivedTitle;
      els.previewMeta.textContent = `${words.toLocaleString()} words · ${raw.length.toLocaleString()} characters`;
      els.previewSnippet.textContent = raw.slice(0, 600) + (raw.length > 600 ? "..." : "");

      const textSections = extractTextSections(raw);
      if (textSections.length > 1) {
        els.sectionsBlock.classList.remove("hidden");
        els.manualRangeBlock.classList.add("hidden");
        renderChapterCheckboxes(textSections, true);
      } else {
        els.sectionsBlock.classList.add("hidden");
      }
    }
  }

  function renderChapterCheckboxes(chapters, isTextSection = false) {
    els.chapterList.innerHTML = "";
    chapters.forEach((ch) => {
      const label = document.createElement("label");
      label.className = "chapter-item";

      const checkbox = document.createElement("input");
      checkbox.type = "checkbox";
      checkbox.checked = true;
      checkbox.dataset.startSec = String(ch.startSec);
      checkbox.dataset.endSec = String(ch.endSec);
      checkbox.dataset.title = ch.title;

      const info = document.createElement("div");
      const titleEl = document.createElement("span");
      titleEl.className = "chapter-title";
      titleEl.textContent = ch.title;
      info.appendChild(titleEl);

      if (!isTextSection) {
        const timeEl = document.createElement("span");
        timeEl.className = "chapter-time";
        timeEl.textContent = `${formatDuration(ch.startSec)} – ${formatDuration(ch.endSec)}`;
        info.appendChild(timeEl);
      }

      label.appendChild(checkbox);
      label.appendChild(info);
      els.chapterList.appendChild(label);
    });
  }

  function renderManualRanges() {
    els.manualRangeList.innerHTML = "";
    state.manualRanges.forEach((range) => {
      const row = document.createElement("div");
      row.className = "manual-range-row";

      const startIn = document.createElement("input");
      startIn.type = "text";
      startIn.className = "text-input";
      startIn.placeholder = "00:00";
      startIn.value = range.startStr;
      startIn.setAttribute("aria-label", "Range start time");
      startIn.addEventListener("input", () => {
        range.startStr = startIn.value;
      });

      const dash = document.createElement("span");
      dash.className = "muted";
      dash.textContent = "to";

      const endIn = document.createElement("input");
      endIn.type = "text";
      endIn.className = "text-input";
      endIn.placeholder = "05:00";
      endIn.value = range.endStr;
      endIn.setAttribute("aria-label", "Range end time");
      endIn.addEventListener("input", () => {
        range.endStr = endIn.value;
      });

      const removeBtn = document.createElement("button");
      removeBtn.type = "button";
      removeBtn.className = "ghost-btn small-btn";
      removeBtn.textContent = "Remove";
      removeBtn.addEventListener("click", () => {
        state.manualRanges = state.manualRanges.filter((r) => r.id !== range.id);
        renderManualRanges();
      });

      row.append(startIn, dash, endIn, removeBtn);
      els.manualRangeList.appendChild(row);
    });
  }

  function setQuestionCount(val) {
    const num = Number(val);
    if (!Number.isFinite(num) || num < 1 || num > 30) {
      els.countValidationMsg.textContent = "Please choose between 1 and 30 questions.";
      els.countValidationMsg.classList.remove("hidden");
      return false;
    }
    els.countValidationMsg.classList.add("hidden");
    state.questionCount = Math.floor(num);
    els.customCountInput.value = String(state.questionCount);
    els.countPresetRow.querySelectorAll(".preset-btn").forEach((btn) => {
      btn.classList.toggle("active", Number(btn.dataset.count) === state.questionCount);
    });
    return true;
  }

  function collectSelectedSections() {
    const sections = [];
    els.chapterList.querySelectorAll('input[type="checkbox"]:checked').forEach((cb) => {
      sections.push({
        startSec: Number(cb.dataset.startSec || 0),
        endSec: Number(cb.dataset.endSec || 0),
        label: cb.dataset.title || "Selected Section",
      });
    });

    if (state.sourceType === "youtube") {
      for (const r of state.manualRanges) {
        const s = parseTimeInput(r.startStr);
        const e = parseTimeInput(r.endStr);
        if (s !== null && e !== null && e >= s) {
          sections.push({
            startSec: s,
            endSec: e,
            label: `Custom ${formatDuration(s)}–${formatDuration(e)}`,
          });
        }
      }
    }
    return sections;
  }

  async function launchQuiz(mode) {
    els.generateErrorBox.classList.add("hidden");
    if (!setQuestionCount(els.customCountInput.value)) {
      return;
    }

    const sections = collectSelectedSections();
    if (
      state.sourceType === "youtube" &&
      els.chapterList.querySelectorAll('input[type="checkbox"]').length > 0 &&
      sections.length === 0
    ) {
      els.generateErrorMessage.textContent =
        "Please select at least one chapter or add a valid manual time range.";
      els.generateErrorBox.classList.remove("hidden");
      return;
    }

    state.mode = mode;
    state.difficulty = els.difficultySelect.value || "balanced";
    state.preferences.stopwatchEnabledInExam = els.examStopwatchToggle.checked;
    savePreferences();

    els.startPracticeBtn.disabled = true;
    els.startExamBtn.disabled = true;
    els.generatingOverlay.classList.remove("hidden");

    try {
      const headers = { "Content-Type": "application/json" };
      const key = getGeminiKey();
      if (key) headers["X-Gemini-Api-Key"] = key;

      const payload = {
        sourceType: state.sourceType,
        lectureId: state.sourceType === "youtube" && state.lecture ? state.lecture.lectureId : null,
        youtubeUrl: state.sourceType === "youtube" && state.lecture ? state.lecture.youtubeUrl || null : null,
        sourceLanguage:
          state.sourceType === "youtube" && state.lecture
            ? state.lecture.detectedLanguage || null
            : null,
        segments:
          state.sourceType === "youtube" && state.lecture && Array.isArray(state.lecture.segments)
            ? state.lecture.segments
            : null,
        pastedText: state.sourceType === "text" ? state.pastedText : null,
        title:
          state.sourceType === "text"
            ? state.pastedTitle || null
            : state.lecture
              ? state.lecture.title
              : null,
        sections,
        questionCount: state.questionCount,
        difficulty: state.difficulty,
        outputLanguage: "en",
      };

      const resp = await fetch("/api/quiz/generate", {
        method: "POST",
        headers,
        body: JSON.stringify(payload),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        els.generateErrorMessage.textContent =
          data.message || "Could not generate quiz questions from the selected content.";
        els.generateErrorBox.classList.remove("hidden");
        return;
      }

      startPlayerWithQuiz(data, mode, sections);
    } catch {
      els.generateErrorMessage.textContent =
        "Network error while generating quiz. Please try again.";
      els.generateErrorBox.classList.remove("hidden");
    } finally {
      els.startPracticeBtn.disabled = false;
      els.startExamBtn.disabled = false;
      els.generatingOverlay.classList.add("hidden");
    }
  }

  // --- Stage 3: Quiz Player ---

  function startPlayerWithQuiz(quizData, mode, selectedSections = []) {
    state.quiz = quizData;
    state.mode = mode;
    state.currentIndex = 0;
    state.answers = {};
    state.quizFinished = false;
    state.stopwatchSeconds = 0;
    stopStopwatch();

    // Save initial quiz record to localStorage
    upsertRecentQuiz({
      id: quizData.quizId,
      title: quizData.title,
      sourceType: quizData.sourceType,
      sourceLanguage: quizData.sourceLanguage ?? state.lecture?.detectedLanguage ?? null,
      outputLanguage: quizData.outputLanguage || "en",
      youtubeUrl: quizData.youtubeUrl || null,
      mode,
      questionCount: quizData.questions.length,
      difficultySetting: state.difficulty,
      selectedSections,
      questions: quizData.questions,
      lastScore: null,
      updatedAt: new Date().toISOString(),
    });

    if (mode === "exam" && state.preferences.stopwatchEnabledInExam) {
      els.examStopwatchDisplay.classList.remove("hidden");
      els.examStopwatchDisplay.textContent = "00:00";
      state.stopwatchTimerId = setInterval(() => {
        state.stopwatchSeconds += 1;
        els.examStopwatchDisplay.textContent = formatDuration(state.stopwatchSeconds);
      }, 1000);
    } else {
      els.examStopwatchDisplay.classList.add("hidden");
    }

    setStage("player");
    renderCurrentQuestion();
  }

  function renderCurrentQuestion() {
    const quiz = state.quiz;
    if (!quiz || !quiz.questions.length) return;
    const total = quiz.questions.length;
    const q = quiz.questions[state.currentIndex];
    const picked = state.answers[q.id] || null;
    const isPracticeRevealed = state.mode === "practice" && Boolean(picked);

    els.playerModeBadge.textContent =
      state.mode === "practice" ? "Practice Mode" : "Exam Mode";
    els.playerProgressText.textContent = `Question ${state.currentIndex + 1} of ${total}`;
    els.playerProgressBar.style.width = `${((state.currentIndex + 1) / total) * 100}%`;

    // Mini question navigator dots
    els.questionNavDots.innerHTML = "";
    quiz.questions.forEach((item, idx) => {
      const dot = document.createElement("button");
      dot.type = "button";
      dot.className = "q-dot";
      dot.textContent = String(idx + 1);
      if (idx === state.currentIndex) dot.classList.add("current");
      const ans = state.answers[item.id];
      if (ans) {
        if (state.mode === "practice") {
          dot.classList.add(ans === item.correctOption ? "dot-correct" : "dot-wrong");
        } else {
          dot.classList.add("answered");
        }
      }
      dot.addEventListener("click", () => {
        state.currentIndex = idx;
        renderCurrentQuestion();
      });
      els.questionNavDots.appendChild(dot);
    });

    // Stem & optional code block
    els.questionStem.innerHTML = renderMathAndFormatting(q.stem);
    if (q.codeSnippet && q.codeSnippet.code) {
      els.questionCodeWrap.classList.remove("hidden");
      els.questionCodeLang.textContent = q.codeSnippet.language || "code";
      highlightCodeElement(
        els.questionCodeBlock,
        q.codeSnippet.language || "",
        q.codeSnippet.code
      );
    } else {
      els.questionCodeWrap.classList.add("hidden");
    }

    // A-D options with subtle keycap hints
    els.optionsList.innerHTML = "";
    const letters = ["A", "B", "C", "D"];
    letters.forEach((letter, idx) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "option-btn";
      btn.dataset.option = letter;
      btn.setAttribute("aria-label", `Option ${letter}: ${q.options[letter] || ""}`);

      if (isPracticeRevealed) {
        btn.disabled = true;
        if (letter === q.correctOption) {
          btn.classList.add("correct");
        } else if (letter === picked) {
          btn.classList.add("incorrect");
        }
      } else if (picked === letter) {
        btn.classList.add("selected");
      }

      const letterBadge = document.createElement("span");
      letterBadge.className = "option-letter";
      letterBadge.textContent = letter;

      const content = document.createElement("span");
      content.className = "option-content";
      content.innerHTML = renderMathAndFormatting(q.options[letter] || "");

      const hint = document.createElement("kbd");
      hint.className = "keycap";
      hint.textContent = `${letter} / ${idx + 1}`;

      btn.append(letterBadge, content, hint);
      btn.addEventListener("click", () => selectOption(letter));
      els.optionsList.appendChild(btn);
    });

    // Practice Mode instant explanation + clickable MM:SS YouTube timestamp
    if (isPracticeRevealed) {
      const isCorrect = picked === q.correctOption;
      els.practiceFeedbackBox.classList.remove("hidden", "verdict-correct", "verdict-wrong");
      els.practiceFeedbackBox.classList.add(isCorrect ? "verdict-correct" : "verdict-wrong");
      els.feedbackVerdict.textContent = isCorrect
        ? "Correct!"
        : `Incorrect — Correct answer is ${q.correctOption}`;
      els.feedbackExplanation.innerHTML = renderMathAndFormatting(q.explanation);

      if (quiz.sourceType === "youtube" && quiz.youtubeUrl && q.timestampLabel) {
        els.feedbackTimestampLink.classList.remove("hidden");
        els.feedbackTimestampLink.textContent = `▶ ${q.timestampLabel}`;
        els.feedbackTimestampLink.href = buildYoutubeTimestampUrl(
          quiz.youtubeUrl,
          q.timestampSec
        );
      } else {
        els.feedbackTimestampLink.classList.add("hidden");
      }
    } else {
      els.practiceFeedbackBox.classList.add("hidden");
    }

    els.prevQuestionBtn.disabled = state.currentIndex === 0;
    const isLast = state.currentIndex === total - 1;
    els.nextBtnLabel.textContent = isLast ? "Finish Quiz" : "Next →";
  }

  function selectOption(letter) {
    if (!state.quiz || state.stage !== "player") return;
    const q = state.quiz.questions[state.currentIndex];
    if (!q) return;
    // Lock option once answered in Practice Mode
    if (state.mode === "practice" && state.answers[q.id]) return;

    state.answers[q.id] = letter;
    renderCurrentQuestion();
  }

  function goPreviousQuestion() {
    if (state.currentIndex > 0) {
      state.currentIndex -= 1;
      renderCurrentQuestion();
    }
  }

  function goNextOrFinish() {
    if (!state.quiz) return;
    if (state.currentIndex < state.quiz.questions.length - 1) {
      state.currentIndex += 1;
      renderCurrentQuestion();
    } else {
      finishQuiz();
    }
  }

  function finishQuiz() {
    if (!state.quiz) return;
    stopStopwatch();
    state.quizFinished = true;

    const totalCount = state.quiz.questions.length;
    let correctCount = 0;
    state.quiz.questions.forEach((q) => {
      if (state.answers[q.id] === q.correctOption) {
        correctCount += 1;
      }
    });
    const percentage = totalCount > 0 ? Math.round((correctCount / totalCount) * 100) : 0;

    // Update saved score in localStorage
    const existing = loadRecentQuizzes().find((r) => r.id === state.quiz.quizId);
    upsertRecentQuiz({
      id: state.quiz.quizId,
      title: state.quiz.title,
      sourceType: state.quiz.sourceType,
      sourceLanguage: state.quiz.sourceLanguage ?? existing?.sourceLanguage ?? null,
      outputLanguage: state.quiz.outputLanguage || "en",
      youtubeUrl: state.quiz.youtubeUrl || null,
      mode: state.mode,
      questionCount: totalCount,
      difficultySetting: existing?.difficultySetting || state.difficulty,
      selectedSections: existing?.selectedSections || [],
      questions: state.quiz.questions,
      lastScore: { correctCount, totalCount, percentage },
      updatedAt: new Date().toISOString(),
    });

    renderResultsStage(correctCount, totalCount, percentage);
    setStage("results");
  }

  // --- Stage 4: Results, Review & Export ---

  function renderResultsStage(correctCount, totalCount, percentage) {
    els.resultPercentage.textContent = `${percentage}%`;
    els.resultFraction.textContent = `${correctCount} / ${totalCount}`;
    els.resultHeadline.textContent =
      percentage >= 80
        ? "Great mastery!"
        : percentage >= 60
          ? "Solid progress!"
          : "Keep practicing!";

    const details = [
      state.quiz.title,
      state.mode === "exam" ? "Exam Mode" : "Practice Mode",
    ];
    if (state.mode === "exam" && state.preferences.stopwatchEnabledInExam) {
      details.push(`Time ${formatDuration(state.stopwatchSeconds)}`);
    }
    els.resultSubline.textContent = details.join(" · ");

    state.reviewVisible = true;
    els.reviewContainer.classList.remove("hidden");
    els.toggleReviewBtn.textContent = "Hide Review";
    renderReviewList();
  }

  function renderReviewList() {
    if (!state.quiz) return;
    els.reviewContainer.innerHTML = "";

    state.quiz.questions.forEach((q, idx) => {
      const picked = state.answers[q.id] || null;
      const isCorrect = picked === q.correctOption;

      const card = document.createElement("div");
      card.className = "review-item";

      const head = document.createElement("div");
      head.className = "review-item-head";

      const left = document.createElement("div");
      left.className = "inline-actions";
      const qNum = document.createElement("strong");
      qNum.textContent = `Question ${idx + 1}`;
      const badge = document.createElement("span");
      badge.className = `review-status ${isCorrect ? "ok" : "bad"}`;
      badge.textContent = isCorrect
        ? "Correct"
        : picked
          ? `Your answer: ${picked} (Correct: ${q.correctOption})`
          : `Unanswered (Correct: ${q.correctOption})`;
      left.append(qNum, badge);
      head.appendChild(left);

      if (state.quiz.sourceType === "youtube" && state.quiz.youtubeUrl && q.timestampLabel) {
        const tsLink = document.createElement("a");
        tsLink.className = "timestamp-badge";
        tsLink.href = buildYoutubeTimestampUrl(state.quiz.youtubeUrl, q.timestampSec);
        tsLink.target = "_blank";
        tsLink.rel = "noopener noreferrer";
        tsLink.textContent = `▶ ${q.timestampLabel}`;
        head.appendChild(tsLink);
      }

      const stem = document.createElement("div");
      stem.className = "question-stem small-text";
      stem.innerHTML = renderMathAndFormatting(q.stem);

      card.append(head, stem);

      if (q.codeSnippet && q.codeSnippet.code) {
        const cw = document.createElement("div");
        cw.className = "code-wrap";
        const pre = document.createElement("pre");
        const code = document.createElement("code");
        highlightCodeElement(code, q.codeSnippet.language || "", q.codeSnippet.code);
        pre.appendChild(code);
        cw.appendChild(pre);
        card.appendChild(cw);
      }

      const optsWrap = document.createElement("div");
      optsWrap.className = "review-options";
      ["A", "B", "C", "D"].forEach((letter) => {
        const optRow = document.createElement("div");
        optRow.className = "review-opt";
        if (letter === q.correctOption) {
          optRow.classList.add("is-correct");
        } else if (letter === picked && picked !== q.correctOption) {
          optRow.classList.add("is-wrong-picked");
        }
        optRow.innerHTML = `<strong>${letter}.</strong> ${renderMathAndFormatting(q.options[letter] || "")}`;
        optsWrap.appendChild(optRow);
      });

      const exp = document.createElement("p");
      exp.className = "muted small-text mb-0";
      exp.innerHTML = `<strong>Explanation:</strong> ${renderMathAndFormatting(q.explanation)}`;

      card.append(optsWrap, exp);
      els.reviewContainer.appendChild(card);
    });
  }

  function buildExportText(format) {
    if (!state.quiz) return "";
    const lines = [];
    if (format === "markdown") {
      lines.push(`# ${state.quiz.title}`);
      if (state.quiz.youtubeUrl) lines.push(`Source: ${state.quiz.youtubeUrl}`);
      lines.push("");
      state.quiz.questions.forEach((q, idx) => {
        lines.push(`### ${idx + 1}. ${q.stem}`);
        if (q.codeSnippet && q.codeSnippet.code) {
          lines.push(`\`\`\`${q.codeSnippet.language || ""}`);
          lines.push(q.codeSnippet.code);
          lines.push("```");
        }
        ["A", "B", "C", "D"].forEach((l) => {
          lines.push(`- **${l}.** ${q.options[l]}`);
        });
        const ts = q.timestampLabel ? ` (${q.timestampLabel})` : "";
        lines.push(`- **Answer:** ${q.correctOption}${ts}`);
        lines.push(`- **Explanation:** ${q.explanation}`);
        lines.push("");
      });
    } else {
      lines.push(state.quiz.title);
      if (state.quiz.youtubeUrl) lines.push(`Source: ${state.quiz.youtubeUrl}`);
      lines.push("=".repeat(Math.min(60, state.quiz.title.length || 20)));
      lines.push("");
      state.quiz.questions.forEach((q, idx) => {
        lines.push(`${idx + 1}. ${q.stem}`);
        if (q.codeSnippet && q.codeSnippet.code) {
          lines.push(q.codeSnippet.code);
        }
        ["A", "B", "C", "D"].forEach((l) => {
          lines.push(`   ${l}) ${q.options[l]}`);
        });
        const ts = q.timestampLabel ? ` [${q.timestampLabel}]` : "";
        lines.push(`   Answer: ${q.correctOption}${ts}`);
        lines.push(`   Explanation: ${q.explanation}`);
        lines.push("");
      });
    }
    return lines.join("\n");
  }

  async function copyExport(format) {
    const text = buildExportText(format);
    if (!text) return;
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      const ta = document.createElement("textarea");
      ta.value = text;
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      document.body.removeChild(ta);
    }
    els.copyConfirmBadge.textContent =
      format === "markdown" ? "Copied Markdown!" : "Copied Plain Text!";
    els.copyConfirmBadge.classList.remove("hidden");
    setTimeout(() => els.copyConfirmBadge.classList.add("hidden"), 2400);
  }

  // --- Recent Quizzes Drawer ---

  function openRecentDrawer() {
    renderRecentList();
    els.recentDrawerBackdrop.classList.remove("hidden");
    els.recentDrawer.classList.remove("hidden");
  }

  function closeRecentDrawer() {
    els.recentDrawerBackdrop.classList.add("hidden");
    els.recentDrawer.classList.add("hidden");
  }

  function renderRecentList() {
    const list = loadRecentQuizzes();
    els.recentQuizList.innerHTML = "";
    if (!list.length) {
      const empty = document.createElement("p");
      empty.className = "muted small-text";
      empty.textContent = "No recent quizzes saved yet. Generate your first quiz to see it here.";
      els.recentQuizList.appendChild(empty);
      return;
    }

    list.forEach((item) => {
      const card = document.createElement("div");
      card.className = "recent-card";

      const top = document.createElement("div");
      top.className = "recent-card-top";

      const title = document.createElement("span");
      title.className = "recent-card-title";
      title.textContent = item.title || "Untitled Quiz";

      const scoreBadge = document.createElement("span");
      scoreBadge.className = "badge";
      scoreBadge.textContent = item.lastScore
        ? `${item.lastScore.percentage}%`
        : `${item.questionCount} Qs`;
      top.append(title, scoreBadge);

      const meta = document.createElement("div");
      meta.className = "recent-card-meta";
      const dateStr = item.updatedAt ? new Date(item.updatedAt).toLocaleDateString() : "";
      meta.textContent = `${item.sourceType === "youtube" ? "YouTube" : "Notes"} · ${
        item.mode === "exam" ? "Exam" : "Practice"
      } · ${item.questionCount} questions${dateStr ? ` · ${dateStr}` : ""}`;

      const actions = document.createElement("div");
      actions.className = "recent-card-actions";

      const retryBtn = document.createElement("button");
      retryBtn.type = "button";
      retryBtn.className = "secondary-btn small-btn";
      retryBtn.textContent = "Retry Quiz";
      retryBtn.addEventListener("click", () => {
        if (isQuizActive() && !window.confirm("Leave current quiz and open this saved quiz?")) {
          return;
        }
        closeRecentDrawer();
        startPlayerWithQuiz(
          {
            quizId: item.id,
            title: item.title,
            sourceType: item.sourceType,
            sourceLanguage: item.sourceLanguage ?? null,
            outputLanguage: item.outputLanguage || "en",
            youtubeUrl: item.youtubeUrl,
            questions: item.questions || [],
          },
          item.mode || "practice",
          item.selectedSections || []
        );
      });

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "ghost-btn small-btn";
      delBtn.textContent = "Delete";
      delBtn.addEventListener("click", () => {
        const updated = loadRecentQuizzes().filter((q) => q.id !== item.id);
        saveRecentQuizzes(updated);
        renderRecentList();
      });

      actions.append(retryBtn, delBtn);
      card.append(top, meta, actions);
      els.recentQuizList.appendChild(card);
    });
  }

  // --- Desktop Keyboard Shortcuts ---

  document.addEventListener("keydown", (event) => {
    if (state.stage !== "player") return;
    if (!els.aiKeyModalBackdrop.classList.contains("hidden")) return;
    if (!els.feedbackModalBackdrop.classList.contains("hidden")) return;
    if (!els.recentDrawer.classList.contains("hidden")) return;

    const tag = (event.target && event.target.tagName) || "";
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
    if (event.metaKey || event.ctrlKey || event.altKey) return;

    const key = event.key;
    const optionMap = {
      "1": "A",
      "2": "B",
      "3": "C",
      "4": "D",
      a: "A",
      A: "A",
      b: "B",
      B: "B",
      c: "C",
      C: "C",
      d: "D",
      D: "D",
    };

    if (optionMap[key]) {
      event.preventDefault();
      selectOption(optionMap[key]);
      return;
    }

    if (key === "ArrowRight" || key === "Enter") {
      event.preventDefault();
      goNextOrFinish();
      return;
    }

    if (key === "ArrowLeft") {
      event.preventDefault();
      goPreviousQuestion();
    }
  });

  // --- Event Wiring ---

  function bindEvents() {
    els.logoResetBtn.addEventListener("click", resetToHome);

    els.themeToggleBtn.addEventListener("click", () => {
      state.preferences.theme = state.preferences.theme === "light" ? "dark" : "light";
      applyTheme(state.preferences.theme);
      savePreferences();
    });

    els.tabYoutubeBtn.addEventListener("click", () => switchInputTab("youtube"));
    els.tabTextBtn.addEventListener("click", () => switchInputTab("text"));

    // Explicit Fetch Video button only (never auto-fetch on paste)
    els.fetchVideoBtn.addEventListener("click", handleFetchVideo);
    els.youtubeUrlInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        handleFetchVideo();
      }
    });

    els.cancelFetchBtn.addEventListener("click", cancelFetchAndSwitchToPaste);
    els.switchToPasteFromErrorBtn.addEventListener("click", () => {
      els.fetchErrorBox.classList.add("hidden");
      switchInputTab("text");
      els.pastedTextInput.focus();
    });
    els.tryAnotherVideoBtn.addEventListener("click", () => {
      els.fetchErrorBox.classList.add("hidden");
      els.youtubeUrlInput.value = "";
      els.youtubeUrlInput.focus();
    });

    els.pastedTextInput.addEventListener("input", updatePastedStats);
    els.loadSampleNotesBtn.addEventListener("click", () => {
      els.pastedTitleInput.value = "Linear Momentum & Binary Search Complexity";
      els.pastedTextInput.value = SAMPLE_NOTES;
      updatePastedStats();
    });
    els.continueFromTextBtn.addEventListener("click", handleContinueFromText);

    els.backToInputBtn.addEventListener("click", () => setStage("input"));
    els.selectAllChaptersBtn.addEventListener("click", () => {
      els.chapterList
        .querySelectorAll('input[type="checkbox"]')
        .forEach((cb) => (cb.checked = true));
    });
    els.clearChaptersBtn.addEventListener("click", () => {
      els.chapterList
        .querySelectorAll('input[type="checkbox"]')
        .forEach((cb) => (cb.checked = false));
    });
    els.addTimeRangeBtn.addEventListener("click", () => {
      state.manualRanges.push({
        id: `rng_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
        startStr: "00:00",
        endStr: formatDuration(Math.min(300, state.lecture?.durationSeconds || 300)),
      });
      renderManualRanges();
    });

    els.countPresetRow.querySelectorAll(".preset-btn").forEach((btn) => {
      btn.addEventListener("click", () => setQuestionCount(btn.dataset.count));
    });
    els.customCountInput.addEventListener("input", () => {
      setQuestionCount(els.customCountInput.value);
    });

    els.startPracticeBtn.addEventListener("click", () => launchQuiz("practice"));
    els.startExamBtn.addEventListener("click", () => launchQuiz("exam"));

    els.prevQuestionBtn.addEventListener("click", goPreviousQuestion);
    els.nextQuestionBtn.addEventListener("click", goNextOrFinish);
    els.quitQuizBtn.addEventListener("click", resetToHome);

    els.toggleReviewBtn.addEventListener("click", () => {
      state.reviewVisible = !state.reviewVisible;
      els.reviewContainer.classList.toggle("hidden", !state.reviewVisible);
      els.toggleReviewBtn.textContent = state.reviewVisible ? "Hide Review" : "Review Answers";
    });
    els.retryQuizBtn.addEventListener("click", () => {
      if (!state.quiz) return;
      startPlayerWithQuiz(state.quiz, state.mode);
    });
    els.createNewQuizBtn.addEventListener("click", () => {
      state.quiz = null;
      state.answers = {};
      setStage("input");
    });

    els.copyPlainBtn.addEventListener("click", () => copyExport("plain"));
    els.copyMarkdownBtn.addEventListener("click", () => copyExport("markdown"));

    // Recent Drawer
    els.recentQuizzesBtn.addEventListener("click", openRecentDrawer);
    els.closeRecentBtn.addEventListener("click", closeRecentDrawer);
    els.recentDrawerBackdrop.addEventListener("click", closeRecentDrawer);
    els.clearHistoryBtn.addEventListener("click", () => {
      if (window.confirm("Clear all saved recent quizzes from this browser?")) {
        saveRecentQuizzes([]);
        renderRecentList();
      }
    });

    // Optional AI Key Modal
    els.aiKeyBtn.addEventListener("click", () => {
      els.geminiKeyInput.value = getGeminiKey();
      els.aiKeyModalBackdrop.classList.remove("hidden");
    });
    els.closeAiKeyModalBtn.addEventListener("click", () =>
      els.aiKeyModalBackdrop.classList.add("hidden")
    );
    els.saveGeminiKeyBtn.addEventListener("click", () => {
      const val = els.geminiKeyInput.value.trim();
      try {
        if (val) localStorage.setItem(STORAGE_KEYS.GEMINI_KEY, val);
        else localStorage.removeItem(STORAGE_KEYS.GEMINI_KEY);
      } catch {
        // ignore
      }
      updateAiKeyBadge();
      els.aiKeyModalBackdrop.classList.add("hidden");
    });
    els.clearGeminiKeyBtn.addEventListener("click", () => {
      els.geminiKeyInput.value = "";
      try {
        localStorage.removeItem(STORAGE_KEYS.GEMINI_KEY);
      } catch {
        // ignore
      }
      updateAiKeyBadge();
      els.aiKeyModalBackdrop.classList.add("hidden");
    });

    // Feedback Modal
    els.reportIssueBtn.addEventListener("click", () => {
      els.feedbackSavedToast.classList.add("hidden");
      els.feedbackModalBackdrop.classList.remove("hidden");
    });
    els.closeFeedbackModalBtn.addEventListener("click", () =>
      els.feedbackModalBackdrop.classList.add("hidden")
    );
    els.copyFeedbackBtn.addEventListener("click", async () => {
      const msg = els.feedbackMessageInput.value.trim() || "(No details entered)";
      const diag = [
        "QUIZ MANIA ByDuaBilal — Feedback",
        `Stage: ${state.stage} | Source: ${state.sourceType}`,
        `Details: ${msg}`,
      ].join("\n");
      try {
        await navigator.clipboard.writeText(diag);
      } catch {
        // ignore
      }
      els.feedbackSavedToast.classList.remove("hidden");
    });
  }

  // Initialize
  loadPreferences();
  updateAiKeyBadge();
  renderRecentBadge();
  updatePastedStats();
  bindEvents();
  setStage("input");
})();
