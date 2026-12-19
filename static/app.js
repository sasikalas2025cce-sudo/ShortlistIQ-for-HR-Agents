/* HireSignal AI — End-to-End Recruiter Workflow Controller */

(() => {
  'use strict';

  const state = {
    activeTab: 'job-studio',
    geminiConfigured: false,
    modelName: 'gemini-3.5-flash-lite',
    demoModeActive: false,

    // Job Studio state
    jobInput: {
      company_name: '',
      role_title: '',
      experience_level: 'Senior (4–7 years)',
      location_mode: '',
      raw_jd: '',
    },
    jobStudio: null, // structured posting + platforms + rubric
    rubric: { must_haves: [], nice_to_haves: [] },
    showRawMarkdown: false,

    // Screener state
    uploadedFiles: [],
    candidates: [], // each gets .id, .decision ('shortlisted'|'rejected'|'pending')
    cohortInsight: '',
    statusFilter: 'all',
    minScore: 0,
    searchQuery: '',
    blindMode: false,
    expandedIds: new Set(),
    compareIds: new Set(),

    // Tab 3 Interview Prep state
    selectedCandidateId: null,
    prepCache: {}, // candidateId -> InterviewPrepOutput
    emailMode: 'invite', // 'invite' | 'rejection'
  };

  // -------------------------------------------------------------------------
  // Helpers
  // -------------------------------------------------------------------------

  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));

  function esc(str) {
    return String(str ?? '')
      .replaceAll('&', '&amp;')
      .replaceAll('<', '&lt;')
      .replaceAll('>', '&gt;')
      .replaceAll('"', '&quot;')
      .replaceAll("'", '&#39;');
  }

  function refreshIcons() {
    if (window.lucide) {
      window.lucide.createIcons();
    }
  }

  function toast(message, type = 'success') {
    const container = $('#toast-container');
    const colors = {
      success: 'bg-slate-900 text-white border-slate-800',
      info: 'bg-indigo-600 text-white border-indigo-500',
      warning: 'bg-amber-600 text-white border-amber-500',
      error: 'bg-rose-600 text-white border-rose-500',
    };
    const el = document.createElement('div');
    el.className = `toast-enter pointer-events-auto rounded-xl border px-4 py-2.5 text-xs font-semibold shadow-xl flex items-center gap-2 ${colors[type] || colors.success}`;
    el.innerHTML = `<span>${esc(message)}</span>`;
    container.appendChild(el);
    setTimeout(() => {
      el.style.opacity = '0';
      el.style.transform = 'translateY(6px)';
      el.style.transition = 'all 0.2s ease';
      setTimeout(() => el.remove(), 220);
    }, 3000);
  }

  function showBanner(text) {
    $('#info-banner-text').textContent = text;
    $('#info-banner').classList.remove('hidden');
  }

  function hideBanner() {
    $('#info-banner').classList.add('hidden');
  }

  async function copyText(text, label = 'Copied to clipboard!') {
    try {
      await navigator.clipboard.writeText(text);
      toast(label, 'success');
    } catch {
      const ta = document.createElement('textarea');
      ta.value = text;
      document.body.appendChild(ta);
      ta.select();
      document.execCommand('copy');
      ta.remove();
      toast(label, 'success');
    }
  }

  function renderSimpleMarkdown(md) {
    const lines = String(md || '').split('\n');
    let html = '';
    let inList = false;

    const formatInline = (txt) =>
      esc(txt)
        .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
        .replace(/\*(.+?)\*/g, '<em>$1</em>');

    for (const rawLine of lines) {
      const line = rawLine.trim();
      if (!line) {
        if (inList) {
          html += '</ul>';
          inList = false;
        }
        continue;
      }
      if (line.startsWith('## ')) {
        if (inList) { html += '</ul>'; inList = false; }
        html += `<h2>${formatInline(line.slice(3))}</h2>`;
      } else if (line.startsWith('# ')) {
        if (inList) { html += '</ul>'; inList = false; }
        html += `<h1>${formatInline(line.slice(2))}</h1>`;
      } else if (line.startsWith('> ')) {
        if (inList) { html += '</ul>'; inList = false; }
        html += `<blockquote>${formatInline(line.slice(2))}</blockquote>`;
      } else if (line.startsWith('- ') || line.startsWith('* ')) {
        if (!inList) {
          html += '<ul>';
          inList = true;
        }
        html += `<li>${formatInline(line.slice(2))}</li>`;
      } else {
        if (inList) { html += '</ul>'; inList = false; }
        html += `<p>${formatInline(line)}</p>`;
      }
    }
    if (inList) html += '</ul>';
    return html;
  }

  function getStatusMeta(status) {
    if (status === 'Top Pick') {
      return {
        badge: 'bg-emerald-50 text-emerald-700 border-emerald-200',
        ring: 'ring-top',
        dot: 'bg-emerald-500',
      };
    }
    if (status === 'Strong Potential') {
      return {
        badge: 'bg-amber-50 text-amber-700 border-amber-200',
        ring: 'ring-strong',
        dot: 'bg-amber-500',
      };
    }
    return {
      badge: 'bg-rose-50 text-rose-700 border-rose-200',
      ring: 'ring-reject',
      dot: 'bg-rose-500',
    };
  }

  function getDisplayName(candidate, rankIndex) {
    if (state.blindMode) {
      return `Candidate #${String(rankIndex + 1).padStart(2, '0')}`;
    }
    return candidate.candidate_name || 'Unnamed Candidate';
  }

  function getShortlistedCandidates() {
    return state.candidates.filter((c) => c.decision === 'shortlisted');
  }

  function updateWorkflowBadges() {
    const b1 = $('#badge-tab-1');
    if (state.jobStudio) {
      b1.classList.remove('hidden');
      b1.textContent = 'Ready';
    } else {
      b1.classList.add('hidden');
    }

    const b2 = $('#badge-tab-2');
    if (state.candidates.length > 0) {
      b2.classList.remove('hidden');
      b2.textContent = `${state.candidates.length}`;
    } else {
      b2.classList.add('hidden');
    }

    const shortlisted = getShortlistedCandidates();
    const b3 = $('#badge-tab-3');
    if (shortlisted.length > 0) {
      b3.classList.remove('hidden');
      b3.textContent = `${shortlisted.length} Shortlisted`;
    } else {
      b3.classList.add('hidden');
    }

    $('#kpi-shortlisted').textContent = String(shortlisted.length);
  }

  // -------------------------------------------------------------------------
  // Tab Navigation
  // -------------------------------------------------------------------------

  function switchTab(tabId) {
    state.activeTab = tabId;
    $$('.tab-btn').forEach((btn) => {
      const isTarget = btn.dataset.tab === tabId;
      btn.classList.toggle('nav-tab-active', isTarget);
      btn.classList.toggle('nav-tab-inactive', !isTarget);
      const stepNum = btn.querySelector('span');
      if (stepNum) {
        if (isTarget) {
          stepNum.className = 'w-5 h-5 rounded-full bg-white/20 flex items-center justify-center text-xs font-bold';
        } else {
          stepNum.className = 'w-5 h-5 rounded-full bg-slate-200/80 text-slate-700 flex items-center justify-center text-xs font-bold';
        }
      }
    });

    $$('.tab-panel').forEach((panel) => {
      panel.classList.toggle('hidden', panel.id !== `panel-${tabId}`);
    });

    if (tabId === 'screener') {
      syncJobContextToScreener();
    } else if (tabId === 'interview-prep') {
      renderShortlistSidebar();
    }
    refreshIcons();
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  // -------------------------------------------------------------------------
  // Status & Demo Mode Bootstrap
  // -------------------------------------------------------------------------

  async function fetchApiStatus() {
    const pill = $('#api-status-pill');
    try {
      const res = await fetch('/api/status');
      const data = await res.json();
      state.geminiConfigured = !!data.gemini_configured;
      state.modelName = data.model || 'gemini-3.5-flash-lite';

      if (state.geminiConfigured) {
        pill.className = 'inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full text-xs font-semibold border border-emerald-200 bg-emerald-50 text-emerald-800';
        pill.innerHTML = `<span class="w-2 h-2 rounded-full bg-emerald-500 animate-pulse"></span><span>Live · ${esc(state.modelName)}</span>`;
      } else {
        pill.className = 'inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full text-xs font-semibold border border-amber-200 bg-amber-50 text-amber-800';
        pill.innerHTML = `<span class="w-2 h-2 rounded-full bg-amber-500"></span><span>Demo Ready · Add Key in .env</span>`;
      }
    } catch {
      pill.className = 'inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full text-xs font-semibold border border-rose-200 bg-rose-50 text-rose-700';
      pill.innerHTML = `<span class="w-2 h-2 rounded-full bg-rose-500"></span><span>Server Offline</span>`;
    }
  }

  async function loadDemoMode() {
    try {
      toast('Loading sample role, rubric & 6 candidate resumes…', 'info');
      const res = await fetch('/api/demo-data');
      const data = await res.json();
      state.demoModeActive = true;

      // Populate Tab 1 inputs
      state.jobInput = { ...data.job_input };
      $('#input-company-name').value = data.job_input.company_name;
      $('#input-role-title').value = data.job_input.role_title;
      $('#input-exp-level').value = data.job_input.experience_level;
      $('#input-location-mode').value = data.job_input.location_mode;
      $('#input-raw-jd').value = data.job_input.raw_jd;

      // Render Job Studio output
      state.jobStudio = data.job_studio;
      state.rubric = JSON.parse(JSON.stringify(data.job_studio.rubric));
      renderJobStudio(data.job_studio, 'demo');

      // Populate Tab 2 results
      state.candidates = data.candidates.map((c, idx) => ({
        ...c,
        id: c.source_id || `cand_${idx}`,
        decision: c.status === 'Top Pick' ? 'shortlisted' : c.status === 'Reject' ? 'rejected' : 'pending',
      }));
      state.cohortInsight = data.cohort_insight;
      state.expandedIds = new Set([state.candidates[0].id]);
      state.compareIds.clear();
      state.prepCache = {};
      state.selectedCandidateId = state.candidates[0].id;

      syncJobContextToScreener(true);
      renderScreenerResults();
      renderShortlistSidebar();
      updateWorkflowBadges();

      showBanner(
        state.geminiConfigured
          ? 'Demo Mode loaded with sample JD, rubric & 6 resumes. Your live Gemini key is active—feel free to upload real PDFs or generate fresh roles!'
          : 'Demo Mode loaded! Everything works interactively right now. To screen your own PDF resumes with live Gemini 3.5 Flash Lite, paste your key into .env and restart Flask.'
      );
      toast('Demo workspace ready! Explore Tabs 1, 2 & 3.', 'success');
      switchTab('screener');
    } catch (err) {
      toast('Failed to load demo data: ' + err.message, 'error');
    }
  }

  // -------------------------------------------------------------------------
  // Tab 1: Job Studio
  // -------------------------------------------------------------------------

  async function fillSampleJd() {
    try {
      const res = await fetch('/api/demo-data');
      const data = await res.json();
      $('#input-company-name').value = data.job_input.company_name;
      $('#input-role-title').value = data.job_input.role_title;
      $('#input-exp-level').value = data.job_input.experience_level;
      $('#input-location-mode').value = data.job_input.location_mode;
      $('#input-raw-jd').value = data.job_input.raw_jd;
      toast('Sample JD pasted—click Generate!', 'info');
    } catch {
      toast('Could not load sample JD.', 'error');
    }
  }

  async function handleJobStudioSubmit(e) {
    e.preventDefault();
    const rawJd = $('#input-raw-jd').value.trim();
    const roleTitle = $('#input-role-title').value.trim();
    const companyName = $('#input-company-name').value.trim() || 'Our Team';
    const expLevel = $('#input-exp-level').value;
    const locationMode = $('#input-location-mode').value.trim() || 'Hybrid / Remote';

    if (!rawJd) {
      toast('Please paste a raw Job Description first.', 'warning');
      $('#input-raw-jd').focus();
      return;
    }

    state.jobInput = {
      company_name: companyName,
      role_title: roleTitle,
      experience_level: expLevel,
      location_mode: locationMode,
      raw_jd: rawJd,
    };

    const btn = $('#btn-generate-job-studio');
    btn.disabled = true;
    $('#job-studio-empty').classList.add('hidden');
    $('#job-studio-results').classList.add('hidden');
    $('#job-studio-loading').classList.remove('hidden');

    try {
      const res = await fetch('/api/job-studio', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(state.jobInput),
      });
      const payload = await res.json();
      if (!res.ok) {
        throw new Error(payload.error || 'Failed to generate Job Studio output.');
      }

      state.jobStudio = payload.data;
      state.rubric = JSON.parse(JSON.stringify(payload.data.rubric || { must_haves: [], nice_to_haves: [] }));
      state.demoModeActive = payload.source === 'demo';
      renderJobStudio(payload.data, payload.source);
      syncJobContextToScreener(true);
      updateWorkflowBadges();

      if (payload.notice) showBanner(payload.notice);
      toast(
        payload.source === 'gemini'
          ? 'Job Studio generated with Gemini 3.5 Flash Lite!'
          : 'Sample Job Studio preview generated.',
        'success'
      );
    } catch (err) {
      $('#job-studio-empty').classList.remove('hidden');
      toast(err.message, 'error');
    } finally {
      btn.disabled = false;
      $('#job-studio-loading').classList.add('hidden');
    }
  }

  function renderJobStudio(data, source) {
    $('#job-studio-empty').classList.add('hidden');
    $('#job-studio-loading').classList.add('hidden');
    $('#job-studio-results').classList.remove('hidden');

    $('#js-source-label').textContent =
      source === 'gemini'
        ? `Generated live by ${state.modelName} · Inclusive language checked`
        : 'Sample Demo Preview · Add GEMINI_API_KEY in .env for custom roles';

    const md = data.polished_posting_markdown || '';
    $('#posting-rendered').innerHTML = renderSimpleMarkdown(md);
    $('#posting-raw').value = md;

    // Bias notes
    const notesList = $('#bias-notes-list');
    const notes = data.bias_check_notes || [];
    $('#bias-notes-wrap').classList.toggle('hidden', notes.length === 0);
    notesList.innerHTML = notes
      .map(
        (n) =>
          `<li class="flex items-start gap-2"><span class="text-emerald-600 font-bold mt-0.5">✓</span><span>${esc(n)}</span></li>`
      )
      .join('');

    // Compensation hint
    const compHint = data.compensation_band_hint || '';
    $('#comp-hint-wrap').classList.toggle('hidden', !compHint);
    $('#comp-hint-text').textContent = compHint;

    // Platforms
    const grid = $('#platforms-grid');
    grid.innerHTML = (data.platforms || [])
      .map((p) => {
        const tierStyles =
          p.tier === 'Primary'
            ? 'bg-emerald-50 text-emerald-700 border-emerald-200'
            : p.tier === 'High-ROI'
              ? 'bg-indigo-50 text-indigo-700 border-indigo-200'
              : 'bg-violet-50 text-violet-700 border-violet-200';
        return `
          <div class="rounded-xl border border-slate-200 bg-slate-50/50 hover:bg-white hover:border-slate-300 transition p-4 flex flex-col justify-between gap-2.5">
            <div>
              <div class="flex items-start justify-between gap-2">
                <div>
                  <h4 class="text-sm font-bold text-slate-900">${esc(p.name)}</h4>
                  <p class="text-[11px] font-medium text-slate-500">${esc(p.category)}</p>
                </div>
                <span class="px-2 py-0.5 rounded-full text-[10px] font-bold border ${tierStyles} whitespace-nowrap">${esc(p.tier)}</span>
              </div>
              <p class="text-xs text-slate-700 leading-relaxed mt-2">${esc(p.reason)}</p>
            </div>
            <div class="pt-2.5 border-t border-slate-200/70 flex items-center justify-between gap-2 text-[11px]">
              <span class="text-slate-500 leading-snug"><strong class="text-slate-700">Tip:</strong> ${esc(p.posting_tip)}</span>
              <span class="font-mono font-bold text-indigo-700 bg-indigo-50 px-2 py-0.5 rounded-md shrink-0">${esc(p.estimated_fit_score)}% fit</span>
            </div>
          </div>
        `;
      })
      .join('');

    renderRubricEditor();
    refreshIcons();
  }

  function renderRubricEditor() {
    const mustList = $('#rubric-must-list');
    const niceList = $('#rubric-nice-list');

    const renderItems = (items, type) =>
      items
        .map(
          (item, idx) => `
          <div class="bg-white rounded-lg border ${type === 'must_haves' ? 'border-indigo-200/80' : 'border-slate-200'} px-3 py-2 flex items-start justify-between gap-2 group">
            <div class="min-w-0">
              <div class="flex items-center gap-1.5 flex-wrap">
                <span class="text-xs font-bold text-slate-900">${esc(item.skill)}</span>
                <span class="text-[10px] font-mono font-semibold px-1.5 py-0.5 rounded bg-slate-100 text-slate-600">${esc(item.weight)} pts</span>
              </div>
              ${item.description ? `<p class="text-[11px] text-slate-500 mt-0.5 leading-snug">${esc(item.description)}</p>` : ''}
            </div>
            <button
              type="button"
              data-remove-rubric="${type}"
              data-remove-idx="${idx}"
              class="text-slate-400 hover:text-rose-600 text-sm font-bold leading-none px-1 shrink-0"
              title="Remove criterion"
            >&times;</button>
          </div>
        `
        )
        .join('');

    mustList.innerHTML = renderItems(state.rubric.must_haves || [], 'must_haves');
    niceList.innerHTML = renderItems(state.rubric.nice_to_haves || [], 'nice_to_haves');

    const mustTotal = (state.rubric.must_haves || []).reduce((s, i) => s + Number(i.weight || 0), 0);
    const niceTotal = (state.rubric.nice_to_haves || []).reduce((s, i) => s + Number(i.weight || 0), 0);
    $('#must-weight-total').textContent = `${mustTotal} pts`;
    $('#nice-weight-total').textContent = `${niceTotal} pts`;

    mustList.querySelectorAll('[data-remove-rubric]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const type = btn.dataset.removeRubric;
        const idx = Number(btn.dataset.removeIdx);
        state.rubric[type].splice(idx, 1);
        renderRubricEditor();
        syncJobContextToScreener();
      });
    });
    niceList.querySelectorAll('[data-remove-rubric]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const type = btn.dataset.removeRubric;
        const idx = Number(btn.dataset.removeIdx);
        state.rubric[type].splice(idx, 1);
        renderRubricEditor();
        syncJobContextToScreener();
      });
    });
  }

  function addRubricItem(type, inputSelector, defaultWeight) {
    const inp = $(inputSelector);
    const skill = inp.value.trim();
    if (!skill) return;
    if (!state.rubric[type]) state.rubric[type] = [];
    state.rubric[type].push({
      skill,
      weight: defaultWeight,
      description: 'Custom recruiter criterion',
    });
    inp.value = '';
    renderRubricEditor();
    syncJobContextToScreener();
    toast(`Added "${skill}" to rubric`, 'info');
  }

  function syncJobContextToScreener(forceOverwrite = false) {
    const roleEl = $('#screener-role-title');
    const jdEl = $('#screener-jd-input');

    const sourceTitle = state.jobStudio?.job_title || state.jobInput.role_title || '';
    const sourceJd = state.jobInput.raw_jd || '';

    if ((forceOverwrite || !roleEl.value.trim()) && sourceTitle) {
      roleEl.value = sourceTitle;
    }
    if ((forceOverwrite || !jdEl.value.trim()) && sourceJd) {
      jdEl.value = sourceJd;
    }

    const mustCount = (state.rubric.must_haves || []).length;
    const niceCount = (state.rubric.nice_to_haves || []).length;
    const indicator = $('#synced-rubric-indicator');
    const chips = $('#active-rubric-chips');

    if (mustCount + niceCount > 0) {
      indicator.className = 'inline-flex items-center gap-1 text-[11px] font-semibold text-emerald-700';
      indicator.innerHTML = `<i data-lucide="check-circle-2" class="w-3.5 h-3.5"></i> Synced from Tab 1 (${mustCount} must · ${niceCount} nice)`;
      chips.innerHTML = [
        ...(state.rubric.must_haves || []).map(
          (i) => `<span class="px-2 py-0.5 rounded-full text-[10px] font-semibold bg-indigo-50 text-indigo-700 border border-indigo-200/80">Must: ${esc(i.skill)}</span>`
        ),
        ...(state.rubric.nice_to_haves || []).map(
          (i) => `<span class="px-2 py-0.5 rounded-full text-[10px] font-semibold bg-slate-100 text-slate-600 border border-slate-200">Nice: ${esc(i.skill)}</span>`
        ),
      ].join('');
    } else {
      indicator.className = 'inline-flex items-center gap-1 text-[11px] font-semibold text-slate-500';
      indicator.innerHTML = `<i data-lucide="link-2" class="w-3 h-3"></i> Using JD from Tab 1 (or paste below)`;
      chips.innerHTML = '';
    }
    refreshIcons();
  }

  // -------------------------------------------------------------------------
  // Tab 2: Batch Resume Screener
  // -------------------------------------------------------------------------

  function renderUploadedFiles() {
    const container = $('#uploaded-files-list');
    container.innerHTML = state.uploadedFiles
      .map(
        (file, idx) => `
        <span class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-indigo-50 border border-indigo-200 text-xs font-medium text-indigo-900">
          <i data-lucide="file-text" class="w-3 h-3 text-indigo-600"></i>
          <span class="max-w-[180px] truncate">${esc(file.name)}</span>
          <span class="text-[10px] text-indigo-500">${Math.max(1, Math.round(file.size / 1024))} KB</span>
          <button type="button" data-remove-file="${idx}" class="text-indigo-400 hover:text-rose-600 font-bold leading-none ml-0.5">&times;</button>
        </span>
      `
      )
      .join('');

    container.querySelectorAll('[data-remove-file]').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.uploadedFiles.splice(Number(btn.dataset.removeFile), 1);
        renderUploadedFiles();
      });
    });
    refreshIcons();
  }

  function addFiles(fileList) {
    const allowed = ['.pdf', '.txt', '.md'];
    let added = 0;
    for (const f of Array.from(fileList)) {
      const ext = f.name.slice(f.name.lastIndexOf('.')).toLowerCase();
      if (!allowed.includes(ext)) {
        toast(`Skipped ${f.name} (only PDF/TXT/MD supported).`, 'warning');
        continue;
      }
      if (!state.uploadedFiles.some((existing) => existing.name === f.name && existing.size === f.size)) {
        state.uploadedFiles.push(f);
        added++;
      }
    }
    if (added > 0) {
      toast(`Added ${added} resume${added > 1 ? 's' : ''} to batch.`, 'info');
    }
    renderUploadedFiles();
  }

  async function runBatchScreening() {
    const roleTitle = $('#screener-role-title').value.trim();
    const rawJd = $('#screener-jd-input').value.trim();

    if (state.uploadedFiles.length === 0) {
      toast('Upload PDF/TXT resumes first—or click "Try 6 Sample Resumes".', 'warning');
      return;
    }
    if (!rawJd) {
      toast('Provide a target Job Description in Tab 1 or Tab 2.', 'warning');
      $('#screener-jd-input').focus();
      return;
    }

    const formData = new FormData();
    state.uploadedFiles.forEach((f) => formData.append('files', f));
    formData.append('job_title', roleTitle);
    formData.append('raw_jd', rawJd);
    formData.append('rubric_json', JSON.stringify(state.rubric));

    const btn = $('#btn-run-screening');
    btn.disabled = true;
    $('#screener-empty').classList.add('hidden');
    $('#screener-results-area').classList.add('hidden');
    $('#screener-loading').classList.remove('hidden');

    try {
      const res = await fetch('/api/screen-resumes', { method: 'POST', body: formData });
      const payload = await res.json();
      if (!res.ok) {
        const msg = payload.hint ? `${payload.error} ${payload.hint}` : payload.error;
        throw new Error(msg || 'Batch screening failed.');
      }

      state.demoModeActive = payload.source === 'demo';
      state.candidates = (payload.candidates || []).map((c, idx) => ({
        ...c,
        id: c.source_id || `cand_${idx}`,
        decision: c.status === 'Top Pick' ? 'shortlisted' : c.status === 'Reject' ? 'rejected' : 'pending',
      }));
      state.cohortInsight = payload.cohort_insight || '';
      state.expandedIds = state.candidates.length ? new Set([state.candidates[0].id]) : new Set();
      state.compareIds.clear();
      state.prepCache = {};
      state.selectedCandidateId = state.candidates[0]?.id || null;

      renderScreenerResults();
      updateWorkflowBadges();

      if (payload.warnings?.length) {
        showBanner('Some files were skipped: ' + payload.warnings.join(' | '));
      }
      toast(`Screened & ranked ${state.candidates.length} candidates!`, 'success');
    } catch (err) {
      $('#screener-empty').classList.remove('hidden');
      showBanner(err.message);
      toast(err.message, 'error');
    } finally {
      btn.disabled = false;
      $('#screener-loading').classList.add('hidden');
    }
  }

  function getFilteredCandidates() {
    const q = state.searchQuery.trim().toLowerCase();
    return state.candidates.filter((c) => {
      if (state.statusFilter === 'shortlisted') {
        if (c.decision !== 'shortlisted') return false;
      } else if (state.statusFilter !== 'all') {
        if (c.status !== state.statusFilter) return false;
      }
      if ((c.match_score || 0) < state.minScore) return false;
      if (q) {
        const haystack = [
          state.blindMode ? '' : c.candidate_name,
          c.current_title,
          c.executive_summary,
          ...(c.skills_matched || []),
          ...(c.skills_missing || []),
        ]
          .join(' ')
          .toLowerCase();
        if (!haystack.includes(q)) return false;
      }
      return true;
    });
  }

  function renderScreenerResults() {
    const hasData = state.candidates.length > 0;
    $('#screener-empty').classList.toggle('hidden', hasData);
    $('#screener-results-area').classList.toggle('hidden', !hasData);
    if (!hasData) return;

    // KPIs
    const total = state.candidates.length;
    const topPicks = state.candidates.filter((c) => c.status === 'Top Pick').length;
    const avgScore = Math.round(state.candidates.reduce((s, c) => s + (c.match_score || 0), 0) / total);
    const shortlisted = getShortlistedCandidates().length;
    const estMins = Math.max(6, total * 6);

    $('#kpi-total').textContent = String(total);
    $('#kpi-top').textContent = String(topPicks);
    $('#kpi-shortlisted').textContent = String(shortlisted);
    $('#kpi-avg').textContent = `${avgScore}%`;
    $('#kpi-time').textContent = estMins >= 60 ? `${(estMins / 60).toFixed(1)}h` : `${estMins}m`;

    $('#cohort-insight-text').textContent = state.cohortInsight || 'Ranked candidates based on weighted rubric coverage and verbatim resume evidence.';

    // Compare button
    const cmpBtn = $('#btn-open-compare');
    $('#compare-count').textContent = String(state.compareIds.size);
    cmpBtn.classList.toggle('hidden', state.compareIds.size < 2);

    // Cards
    const filtered = getFilteredCandidates();
    $('#leaderboard-empty-filter').classList.toggle('hidden', filtered.length > 0);
    const list = $('#leaderboard-list');

    list.innerHTML = filtered
      .map((c) => {
        const globalRank = state.candidates.findIndex((x) => x.id === c.id);
        const meta = getStatusMeta(c.status);
        const isExpanded = state.expandedIds.has(c.id);
        const isShortlisted = c.decision === 'shortlisted';
        const isRejected = c.decision === 'rejected';
        const isCompared = state.compareIds.has(c.id);
        const bd = c.score_breakdown || {};

        const displayName = getDisplayName(c, globalRank);
        const displayLoc = state.blindMode ? 'Location Masked' : c.location || 'Not specified';
        const displayEmail = state.blindMode ? 'Email hidden (Blind Mode)' : c.email || 'No email found';

        const decisionChip = isShortlisted
          ? `<span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-indigo-600 text-white">Shortlisted</span>`
          : isRejected
            ? `<span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-slate-200 text-slate-600">Passed</span>`
            : '';

        return `
          <article class="candidate-card bg-white rounded-2xl border ${isShortlisted ? 'border-indigo-300' : 'border-slate-200/90'} overflow-hidden">
            <!-- Summary Row -->
            <div class="p-4 sm:p-5 flex flex-col lg:flex-row lg:items-center gap-4">
              <div class="flex items-start sm:items-center gap-4 flex-1 min-w-0">
                <!-- Rank + Score Ring -->
                <div class="flex items-center gap-3 shrink-0">
                  <span class="w-6 text-center text-xs font-mono font-bold text-slate-400">#${globalRank + 1}</span>
                  <div class="score-ring ${meta.ring}" style="--score:${c.match_score}">
                    <span class="score-ring-value">${c.match_score}%</span>
                  </div>
                </div>

                <!-- Candidate Core Info -->
                <div class="min-w-0 flex-1">
                  <div class="flex items-center gap-2 flex-wrap">
                    <h3 class="text-base font-bold text-slate-900 ${state.blindMode ? 'tracking-wide font-mono' : ''}">${esc(displayName)}</h3>
                    <span class="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-[11px] font-bold border ${meta.badge}">
                      <span class="w-1.5 h-1.5 rounded-full ${meta.dot}"></span>
                      ${esc(c.status)}
                    </span>
                    ${decisionChip}
                  </div>
                  <p class="text-xs text-slate-500 mt-0.5">
                    <span class="font-semibold text-slate-700">${esc(c.current_title)}</span>
                    · ${esc(c.years_experience)} · ${esc(displayLoc)}
                  </p>
                  <p class="text-xs text-slate-600 mt-1.5 line-clamp-2 leading-relaxed">${esc(c.executive_summary)}</p>

                  <!-- Matched Skills Chips -->
                  <div class="flex flex-wrap gap-1.5 mt-2.5">
                    ${(c.skills_matched || [])
                      .slice(0, 7)
                      .map(
                        (s) =>
                          `<span class="px-2 py-0.5 rounded-md text-[11px] font-medium bg-emerald-50 text-emerald-700 border border-emerald-200/70">${esc(s)}</span>`
                      )
                      .join('')}
                    ${(c.skills_matched || []).length > 7
                      ? `<span class="px-2 py-0.5 rounded-md text-[11px] font-medium bg-slate-100 text-slate-500">+${c.skills_matched.length - 7} more</span>`
                      : ''}
                  </div>
                </div>
              </div>

              <!-- Recruiter Actions -->
              <div class="flex flex-wrap lg:flex-col items-center lg:items-end justify-between gap-2 shrink-0 pt-3 lg:pt-0 border-t lg:border-t-0 border-slate-100">
                <div class="flex items-center gap-1.5">
                  <button
                    type="button"
                    data-action="shortlist"
                    data-id="${esc(c.id)}"
                    class="px-3 py-1.5 rounded-lg text-xs font-bold transition border ${
                      isShortlisted
                        ? 'bg-indigo-600 text-white border-indigo-600 shadow-sm'
                        : 'bg-white text-slate-700 border-slate-200 hover:border-indigo-300 hover:text-indigo-700'
                    }"
                  >
                    ${isShortlisted ? '✓ Shortlisted' : 'Shortlist'}
                  </button>
                  <button
                    type="button"
                    data-action="reject"
                    data-id="${esc(c.id)}"
                    class="px-2.5 py-1.5 rounded-lg text-xs font-semibold transition border ${
                      isRejected
                        ? 'bg-rose-600 text-white border-rose-600'
                        : 'bg-white text-slate-500 border-slate-200 hover:border-rose-300 hover:text-rose-700'
                    }"
                  >
                    Reject
                  </button>
                </div>

                <div class="flex items-center gap-1.5">
                  <button
                    type="button"
                    data-action="compare"
                    data-id="${esc(c.id)}"
                    class="px-2.5 py-1 rounded-lg text-[11px] font-semibold border transition ${
                      isCompared
                        ? 'bg-violet-600 text-white border-violet-600'
                        : 'bg-slate-50 text-slate-600 border-slate-200 hover:bg-violet-50 hover:text-violet-700'
                    }"
                  >
                    ${isCompared ? 'Selected ✓' : 'Compare'}
                  </button>
                  <button
                    type="button"
                    data-action="prep"
                    data-id="${esc(c.id)}"
                    class="px-2.5 py-1 rounded-lg text-[11px] font-semibold bg-emerald-50 hover:bg-emerald-100 text-emerald-700 border border-emerald-200 transition"
                  >
                    Interview Prep →
                  </button>
                  <button
                    type="button"
                    data-action="toggle-expand"
                    data-id="${esc(c.id)}"
                    class="px-2.5 py-1 rounded-lg text-[11px] font-semibold bg-slate-100 hover:bg-slate-200 text-slate-700 transition"
                  >
                    ${isExpanded ? 'Hide Reasoning ▲' : 'Reasoning Card ▼'}
                  </button>
                </div>
              </div>
            </div>

            <!-- Expandable Reasoning Card -->
            <div class="${isExpanded ? '' : 'hidden'} border-t border-slate-200/80 bg-slate-50/60 p-4 sm:p-5 space-y-4">
              <!-- Breakdown Bars -->
              <div class="grid grid-cols-2 sm:grid-cols-4 gap-3">
                ${[
                  ['Must-Have Fit', bd.must_have_score ?? c.match_score, 'bg-indigo-600'],
                  ['Nice-to-Have', bd.nice_to_have_score ?? Math.max(0, c.match_score - 12), 'bg-violet-500'],
                  ['Experience', bd.experience_score ?? c.match_score, 'bg-emerald-600'],
                  ['Measurable Impact', bd.impact_score ?? c.match_score, 'bg-amber-500'],
                ]
                  .map(
                    ([label, val, color]) => `
                    <div class="bg-white rounded-xl border border-slate-200/80 p-3">
                      <div class="flex items-center justify-between text-[11px] font-semibold text-slate-600 mb-1.5">
                        <span>${label}</span>
                        <span class="font-mono font-bold text-slate-900">${val}%</span>
                      </div>
                      <div class="w-full h-1.5 rounded-full bg-slate-100 overflow-hidden">
                        <div class="h-full rounded-full ${color}" style="width:${Math.min(100, Math.max(0, val))}%"></div>
                      </div>
                    </div>
                  `
                  )
                  .join('')}
              </div>

              <!-- Strengths & Red Flags -->
              <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
                <div class="bg-white rounded-xl border border-emerald-200/80 p-4">
                  <h4 class="text-xs font-bold uppercase tracking-wider text-emerald-700 mb-2.5 flex items-center gap-1.5">
                    <i data-lucide="thumbs-up" class="w-3.5 h-3.5"></i>
                    Key Strengths
                  </h4>
                  <ul class="space-y-2 text-xs text-slate-700 leading-relaxed">
                    ${(c.strengths || [])
                      .map((s) => `<li class="flex items-start gap-2"><span class="text-emerald-600 font-bold mt-0.5">+</span><span>${esc(s)}</span></li>`)
                      .join('')}
                  </ul>
                </div>

                <div class="bg-white rounded-xl border border-rose-200/80 p-4">
                  <h4 class="text-xs font-bold uppercase tracking-wider text-rose-700 mb-2.5 flex items-center gap-1.5">
                    <i data-lucide="alert-triangle" class="w-3.5 h-3.5"></i>
                    Red Flags &amp; Gaps to Verify
                  </h4>
                  <ul class="space-y-2 text-xs text-slate-700 leading-relaxed">
                    ${(c.red_flags || [])
                      .map((r) => `<li class="flex items-start gap-2"><span class="text-rose-600 font-bold mt-0.5">!</span><span>${esc(r)}</span></li>`)
                      .join('')}
                  </ul>
                  ${(c.skills_missing || []).length
                    ? `<div class="mt-3 pt-2.5 border-t border-slate-100 flex flex-wrap gap-1">
                        ${c.skills_missing.map((m) => `<span class="px-2 py-0.5 rounded text-[10px] font-semibold bg-rose-50 text-rose-700 border border-rose-200/70">Missing: ${esc(m)}</span>`).join('')}
                      </div>`
                    : ''}
                </div>
              </div>

              <!-- Verbatim Evidence Snippets -->
              ${(c.evidence_snippets || []).length
                ? `<div>
                    <h4 class="text-xs font-bold uppercase tracking-wider text-slate-500 mb-2 flex items-center gap-1.5">
                      <i data-lucide="quote" class="w-3.5 h-3.5"></i>
                      Evidence Snippets from Resume
                    </h4>
                    <div class="grid grid-cols-1 md:grid-cols-3 gap-3">
                      ${c.evidence_snippets
                        .map(
                          (ev) => `
                          <div class="bg-white rounded-xl border border-slate-200 p-3">
                            <span class="inline-block px-2 py-0.5 rounded text-[10px] font-bold bg-indigo-50 text-indigo-700 mb-1.5">${esc(ev.label)}</span>
                            <p class="text-xs italic text-slate-800 leading-relaxed">"${esc(ev.quote)}"</p>
                            <p class="text-[11px] text-slate-500 mt-1.5">${esc(ev.relevance)}</p>
                          </div>
                        `
                        )
                        .join('')}
                    </div>
                  </div>`
                : ''}

              <!-- Rubric Checklist Matrix -->
              ${(c.rubric_checks || []).length
                ? `<div>
                    <h4 class="text-xs font-bold uppercase tracking-wider text-slate-500 mb-2">Rubric Verification Matrix</h4>
                    <div class="bg-white rounded-xl border border-slate-200 divide-y divide-slate-100 overflow-hidden">
                      ${c.rubric_checks
                        .map((rc) => {
                          const metBadge =
                            rc.met === 'Met'
                              ? 'bg-emerald-50 text-emerald-700 border-emerald-200'
                              : rc.met === 'Partial'
                                ? 'bg-amber-50 text-amber-700 border-amber-200'
                                : 'bg-rose-50 text-rose-700 border-rose-200';
                          return `
                            <div class="px-3.5 py-2 flex flex-wrap items-center justify-between gap-2 text-xs">
                              <div class="flex items-center gap-2">
                                <span class="px-1.5 py-0.5 rounded text-[9px] font-bold uppercase ${rc.type === 'must_have' ? 'bg-indigo-100 text-indigo-700' : 'bg-slate-100 text-slate-600'}">${rc.type === 'must_have' ? 'Must' : 'Nice'}</span>
                                <span class="font-semibold text-slate-900">${esc(rc.criterion)}</span>
                              </div>
                              <div class="flex items-center gap-2.5">
                                <span class="text-[11px] text-slate-500">${esc(rc.note)}</span>
                                <span class="px-2 py-0.5 rounded-full text-[10px] font-bold border ${metBadge}">${esc(rc.met)}</span>
                              </div>
                            </div>
                          `;
                        })
                        .join('')}
                    </div>
                  </div>`
                : ''}

              <!-- Card footer meta -->
              <div class="flex flex-wrap items-center justify-between gap-2 pt-1 text-[11px] text-slate-500">
                <span><strong>Next Step:</strong> ${esc(c.recommended_next_step)} · <span class="font-mono">${esc(displayEmail)}</span></span>
                <span>Source: <span class="font-mono">${esc(state.blindMode ? 'Masked_Resume' : c.filename)}</span></span>
              </div>
            </div>
          </article>
        `;
      })
      .join('');

    // Wire action buttons
    list.querySelectorAll('[data-action]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const action = btn.dataset.action;
        const id = btn.dataset.id;
        const cand = state.candidates.find((x) => x.id === id);
        if (!cand) return;

        if (action === 'toggle-expand') {
          if (state.expandedIds.has(id)) state.expandedIds.delete(id);
          else state.expandedIds.add(id);
          renderScreenerResults();
        } else if (action === 'shortlist') {
          cand.decision = cand.decision === 'shortlisted' ? 'pending' : 'shortlisted';
          updateWorkflowBadges();
          renderScreenerResults();
          if (cand.decision === 'shortlisted') toast('Added to Shortlist & Tab 3 Queue!', 'success');
        } else if (action === 'reject') {
          cand.decision = cand.decision === 'rejected' ? 'pending' : 'rejected';
          updateWorkflowBadges();
          renderScreenerResults();
        } else if (action === 'compare') {
          if (state.compareIds.has(id)) {
            state.compareIds.delete(id);
          } else {
            if (state.compareIds.size >= 2) {
              const first = state.compareIds.values().next().value;
              state.compareIds.delete(first);
            }
            state.compareIds.add(id);
          }
          renderScreenerResults();
        } else if (action === 'prep') {
          cand.decision = 'shortlisted';
          state.selectedCandidateId = cand.id;
          updateWorkflowBadges();
          switchTab('interview-prep');
          loadInterviewPrep(cand);
        }
      });
    });

    refreshIcons();
  }

  function openCompareModal() {
    const ids = Array.from(state.compareIds).slice(0, 2);
    if (ids.length < 2) return;
    const body = $('#compare-modal-body');
    body.innerHTML = ids
      .map((id) => {
        const c = state.candidates.find((x) => x.id === id);
        const rank = state.candidates.findIndex((x) => x.id === id);
        const meta = getStatusMeta(c.status);
        const name = getDisplayName(c, rank);
        return `
          <div class="rounded-2xl border border-slate-200 bg-slate-50/50 p-5 space-y-4">
            <div class="flex items-center gap-3.5">
              <div class="score-ring ${meta.ring}" style="--score:${c.match_score}">
                <span class="score-ring-value">${c.match_score}%</span>
              </div>
              <div>
                <h4 class="text-base font-bold text-slate-900">${esc(name)}</h4>
                <p class="text-xs text-slate-500">${esc(c.current_title)} · ${esc(c.years_experience)}</p>
                <span class="inline-block mt-1 px-2 py-0.5 rounded-full text-[10px] font-bold border ${meta.badge}">${esc(c.status)}</span>
              </div>
            </div>
            <div class="bg-white rounded-xl border border-slate-200 p-3">
              <p class="text-[11px] font-bold text-indigo-700 uppercase tracking-wider mb-1">Standout Signal</p>
              <p class="text-xs text-slate-800">${esc(c.standout_signal)}</p>
            </div>
            <div>
              <p class="text-[11px] font-bold text-emerald-700 uppercase tracking-wider mb-1.5">Strengths</p>
              <ul class="space-y-1 text-xs text-slate-700">${(c.strengths || []).map((s) => `<li>+ ${esc(s)}</li>`).join('')}</ul>
            </div>
            <div>
              <p class="text-[11px] font-bold text-rose-700 uppercase tracking-wider mb-1.5">Gaps / Red Flags</p>
              <ul class="space-y-1 text-xs text-slate-700">${(c.red_flags || []).map((r) => `<li>! ${esc(r)}</li>`).join('')}</ul>
            </div>
            <div class="pt-2 border-t border-slate-200">
              <p class="text-[11px] font-bold text-slate-500 uppercase tracking-wider mb-1.5">Matched Skills (${(c.skills_matched || []).length})</p>
              <div class="flex flex-wrap gap-1">${(c.skills_matched || []).map((s) => `<span class="px-2 py-0.5 rounded text-[10px] font-semibold bg-emerald-50 text-emerald-700 border border-emerald-200/70">${esc(s)}</span>`).join('')}</div>
            </div>
          </div>
        `;
      })
      .join('');
    $('#compare-modal').classList.remove('hidden');
  }

  async function exportShortlistCsv() {
    const shortlisted = getShortlistedCandidates();
    if (shortlisted.length === 0) {
      toast('Shortlist at least one candidate before exporting CSV.', 'warning');
      return;
    }
    try {
      const res = await fetch('/api/export-csv', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          candidates: shortlisted,
          job_title: $('#screener-role-title').value.trim() || 'Shortlist',
          blind_mode: state.blindMode,
        }),
      });
      if (!res.ok) throw new Error('CSV export failed.');
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = 'hiresignal_shortlist.csv';
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      toast(`Exported ${shortlisted.length} shortlisted candidate(s) to CSV!`, 'success');
    } catch (err) {
      toast(err.message, 'error');
    }
  }

  // -------------------------------------------------------------------------
  // Tab 3: Interview Prep & Outreach
  // -------------------------------------------------------------------------

  function renderShortlistSidebar() {
    const shortlisted = getShortlistedCandidates();
    $('#shortlist-sidebar-count').textContent = String(shortlisted.length);
    $('#shortlist-sidebar-empty').classList.toggle('hidden', shortlisted.length > 0);
    const list = $('#shortlist-sidebar-list');

    if (shortlisted.length === 0) {
      list.innerHTML = '';
      $('#prep-empty').classList.remove('hidden');
      $('#prep-results').classList.add('hidden');
      return;
    }

    if (!state.selectedCandidateId || !shortlisted.some((c) => c.id === state.selectedCandidateId)) {
      state.selectedCandidateId = shortlisted[0].id;
    }

    list.innerHTML = shortlisted
      .map((c) => {
        const rank = state.candidates.findIndex((x) => x.id === c.id);
        const isSelected = c.id === state.selectedCandidateId;
        const meta = getStatusMeta(c.status);
        const name = getDisplayName(c, rank);
        return `
          <button
            type="button"
            data-select-cand="${esc(c.id)}"
            class="w-full text-left rounded-xl border p-3 transition flex items-center justify-between gap-2 ${
              isSelected
                ? 'border-indigo-500 bg-indigo-50/70 shadow-sm'
                : 'border-slate-200 bg-slate-50/50 hover:bg-white hover:border-slate-300'
            }"
          >
            <div class="min-w-0">
              <p class="text-sm font-bold text-slate-900 truncate">${esc(name)}</p>
              <p class="text-[11px] text-slate-500 truncate">${esc(c.current_title)}</p>
            </div>
            <span class="px-2 py-0.5 rounded-full text-xs font-mono font-bold border ${meta.badge} shrink-0">${c.match_score}%</span>
          </button>
        `;
      })
      .join('');

    list.querySelectorAll('[data-select-cand]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const cand = state.candidates.find((c) => c.id === btn.dataset.selectCand);
        if (!cand) return;
        state.selectedCandidateId = cand.id;
        renderShortlistSidebar();
        loadInterviewPrep(cand);
      });
    });

    const activeCand = shortlisted.find((c) => c.id === state.selectedCandidateId);
    if (activeCand && state.prepCache[activeCand.id]) {
      renderInterviewPrep(activeCand, state.prepCache[activeCand.id]);
    } else if (activeCand && $('#prep-results').classList.contains('hidden')) {
      loadInterviewPrep(activeCand);
    }
  }

  async function loadInterviewPrep(candidate, forceRefresh = false) {
    if (!forceRefresh && state.prepCache[candidate.id]) {
      renderInterviewPrep(candidate, state.prepCache[candidate.id]);
      return;
    }

    $('#prep-empty').classList.add('hidden');
    $('#prep-results').classList.add('hidden');
    $('#prep-loading').classList.remove('hidden');

    try {
      const res = await fetch('/api/interview-prep', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          candidate,
          job_title: $('#screener-role-title').value.trim() || state.jobStudio?.job_title || 'Senior Backend Engineer',
          raw_jd: $('#screener-jd-input').value.trim() || state.jobInput.raw_jd || '',
          company_name: $('#input-company-name').value.trim() || state.jobInput.company_name || 'NovaFlow AI',
          recruiter_name: $('#input-recruiter-name').value.trim() || 'Hiring Team',
          interview_duration: $('#input-interview-duration').value,
          use_demo: state.demoModeActive && !state.geminiConfigured,
        }),
      });
      const payload = await res.json();
      if (!res.ok) throw new Error(payload.error || 'Could not generate interview kit.');
      state.prepCache[candidate.id] = payload.data;
      renderInterviewPrep(candidate, payload.data);
      toast(
        payload.source === 'gemini'
          ? 'Generated gap-targeted interview pack!'
          : 'Sample interview pack ready!',
        'success'
      );
    } catch (err) {
      $('#prep-empty').classList.remove('hidden');
      toast(err.message, 'error');
    } finally {
      $('#prep-loading').classList.add('hidden');
    }
  }

  function renderInterviewPrep(candidate, prep) {
    $('#prep-empty').classList.add('hidden');
    $('#prep-loading').classList.add('hidden');
    $('#prep-results').classList.remove('hidden');

    const rank = state.candidates.findIndex((c) => c.id === candidate.id);
    const meta = getStatusMeta(candidate.status);
    const ring = $('#prep-score-ring');
    ring.className = `score-ring ring-lg ${meta.ring}`;
    ring.style.setProperty('--score', candidate.match_score);
    $('#prep-score-value').textContent = `${candidate.match_score}%`;

    $('#prep-cand-name').textContent = getDisplayName(candidate, rank);
    const statusEl = $('#prep-cand-status');
    statusEl.className = `px-2.5 py-0.5 rounded-full text-[11px] font-bold border ${meta.badge}`;
    statusEl.textContent = candidate.status;
    $('#prep-cand-meta').textContent = `${candidate.current_title} · ${candidate.years_experience} · ${state.blindMode ? 'Masked Email' : candidate.email || 'No email'}`;

    $('#prep-cand-gaps').innerHTML = (candidate.skills_missing || [])
      .slice(0, 4)
      .map((g) => `<span class="px-2 py-0.5 rounded-full text-[10px] font-semibold bg-rose-50 text-rose-700 border border-rose-200/70">Target Gap: ${esc(g)}</span>`)
      .join('');

    $('#prep-focus-note').textContent = prep.interviewer_focus_note || '';

    $('#prep-questions-list').innerHTML = (prep.questions || [])
      .map((q, idx) => {
        const diffColor =
          q.difficulty === 'High Signal'
            ? 'bg-rose-50 text-rose-700 border-rose-200'
            : q.difficulty === 'Stretch'
              ? 'bg-violet-50 text-violet-700 border-violet-200'
              : 'bg-indigo-50 text-indigo-700 border-indigo-200';
        return `
          <div class="rounded-xl border border-slate-200 bg-slate-50/50 p-4 space-y-2.5">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <div class="flex items-center gap-2 flex-wrap">
                <span class="w-6 h-6 rounded-lg bg-slate-900 text-white text-xs font-bold flex items-center justify-center">Q${idx + 1}</span>
                <span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-white border border-slate-200 text-slate-700">${esc(q.category)}</span>
                <span class="px-2 py-0.5 rounded-full text-[10px] font-bold border ${diffColor}">${esc(q.difficulty)}</span>
              </div>
              <span class="text-[11px] font-semibold text-rose-700 bg-rose-50 px-2.5 py-0.5 rounded-full border border-rose-200/60">Probes: ${esc(q.target_gap)}</span>
            </div>
            <p class="text-sm font-semibold text-slate-900 leading-relaxed">${esc(q.question)}</p>
            <div class="grid grid-cols-1 md:grid-cols-2 gap-2.5 pt-1">
              <div class="rounded-lg bg-emerald-50/70 border border-emerald-200/60 p-2.5 text-[11px] text-emerald-950">
                <strong class="block text-emerald-800 mb-0.5">What Great Looks Like:</strong>
                ${esc(q.what_good_looks_like)}
              </div>
              <div class="rounded-lg bg-indigo-50/70 border border-indigo-200/60 p-2.5 text-[11px] text-indigo-950">
                <strong class="block text-indigo-800 mb-0.5">Follow-Up Probe:</strong>
                ${esc(q.follow_up_probe)}
              </div>
            </div>
          </div>
        `;
      })
      .join('');

    updateEmailDraft(candidate, prep);
    refreshIcons();
  }

  function updateEmailDraft(candidate, prep) {
    const isInvite = state.emailMode === 'invite';
    $$('.email-mode-btn').forEach((btn) => {
      const active = btn.dataset.emailMode === state.emailMode;
      btn.className = `email-mode-btn px-3 py-1.5 rounded-lg text-xs font-semibold transition ${
        active ? 'bg-white text-slate-900 shadow-sm' : 'text-slate-600 hover:text-slate-900'
      }`;
    });

    const subject = isInvite ? prep.invite_email_subject : prep.warm_rejection_subject;
    const body = isInvite ? prep.invite_email_body : prep.warm_rejection_body;
    $('#prep-email-subject').value = subject || '';
    $('#prep-email-body').value = body || '';

    const to = candidate.email && !state.blindMode ? encodeURIComponent(candidate.email) : '';
    $('#btn-mailto-email').href = `mailto:${to}?subject=${encodeURIComponent(subject || '')}&body=${encodeURIComponent(body || '')}`;
  }

  // -------------------------------------------------------------------------
  // Event Wiring
  // -------------------------------------------------------------------------

  function initEvents() {
    // Tabs
    $$('.tab-btn').forEach((btn) => {
      btn.addEventListener('click', () => switchTab(btn.dataset.tab));
    });

    // Banner close
    $('#info-banner-close').addEventListener('click', hideBanner);

    // Demo buttons
    $('#btn-load-demo').addEventListener('click', loadDemoMode);
    $$('.js-trigger-demo').forEach((btn) => btn.addEventListener('click', loadDemoMode));

    // Tab 1 events
    $('#btn-fill-sample-jd').addEventListener('click', fillSampleJd);
    $('#form-job-studio').addEventListener('submit', handleJobStudioSubmit);
    $('#btn-toggle-md-raw').addEventListener('click', () => {
      state.showRawMarkdown = !state.showRawMarkdown;
      $('#posting-rendered').classList.toggle('hidden', state.showRawMarkdown);
      $('#posting-raw').classList.toggle('hidden', !state.showRawMarkdown);
      $('#btn-toggle-md-raw').textContent = state.showRawMarkdown ? 'Formatted Preview' : 'Raw Markdown';
    });
    $('#btn-copy-posting').addEventListener('click', () => {
      copyText($('#posting-raw').value, 'Job posting copied to clipboard!');
    });
    $('#btn-add-must').addEventListener('click', () => addRubricItem('must_haves', '#add-must-input', 15));
    $('#btn-add-nice').addEventListener('click', () => addRubricItem('nice_to_haves', '#add-nice-input', 8));
    $('#add-must-input').addEventListener('keydown', (e) => {
      if (e.key === 'Enter') { e.preventDefault(); addRubricItem('must_haves', '#add-must-input', 15); }
    });
    $('#add-nice-input').addEventListener('keydown', (e) => {
      if (e.key === 'Enter') { e.preventDefault(); addRubricItem('nice_to_haves', '#add-nice-input', 8); }
    });
    $('#btn-send-to-screener').addEventListener('click', () => {
      syncJobContextToScreener(true);
      switchTab('screener');
      toast('JD & rubric synced to Batch Resume Screener!', 'success');
    });

    // Tab 2 dropzone & upload
    const dropzone = $('#dropzone');
    const fileInput = $('#file-input');
    dropzone.addEventListener('click', () => fileInput.click());
    fileInput.addEventListener('change', (e) => {
      addFiles(e.target.files);
      fileInput.value = '';
    });
    ['dragenter', 'dragover'].forEach((evt) => {
      dropzone.addEventListener(evt, (e) => {
        e.preventDefault();
        dropzone.classList.add('dropzone-active');
      });
    });
    ['dragleave', 'drop'].forEach((evt) => {
      dropzone.addEventListener(evt, (e) => {
        e.preventDefault();
        dropzone.classList.remove('dropzone-active');
      });
    });
    dropzone.addEventListener('drop', (e) => {
      if (e.dataTransfer?.files?.length) addFiles(e.dataTransfer.files);
    });

    $('#btn-run-screening').addEventListener('click', runBatchScreening);

    // Tab 2 filters
    $$('.filter-pill').forEach((pill) => {
      pill.addEventListener('click', () => {
        state.statusFilter = pill.dataset.statusFilter;
        $$('.filter-pill').forEach((p) => {
          const active = p === pill;
          p.className = `filter-pill px-3 py-1.5 rounded-lg text-xs font-semibold transition ${
            active ? 'bg-white text-slate-900 shadow-sm' : 'text-slate-600 hover:text-slate-900'
          }`;
        });
        renderScreenerResults();
      });
    });
    $('#filter-min-score').addEventListener('input', (e) => {
      state.minScore = Number(e.target.value);
      $('#filter-min-score-val').textContent = `${state.minScore}%`;
      renderScreenerResults();
    });
    $('#filter-search').addEventListener('input', (e) => {
      state.searchQuery = e.target.value;
      renderScreenerResults();
    });

    // Blind mode toggle
    $('#btn-blind-toggle').addEventListener('click', () => {
      state.blindMode = !state.blindMode;
      const btn = $('#btn-blind-toggle');
      btn.className = state.blindMode
        ? 'inline-flex items-center gap-1.5 px-3 py-2 rounded-xl text-xs font-bold border border-indigo-600 bg-indigo-600 text-white shadow-sm transition'
        : 'inline-flex items-center gap-1.5 px-3 py-2 rounded-xl text-xs font-semibold border border-slate-200 bg-white hover:bg-slate-50 text-slate-700 transition';
      toast(
        state.blindMode
          ? 'Blind Screening ON — names, emails & locations masked.'
          : 'Blind Screening OFF — full profiles visible.',
        'info'
      );
      renderScreenerResults();
      if (state.activeTab === 'interview-prep') renderShortlistSidebar();
    });

    // Compare modal
    $('#btn-open-compare').addEventListener('click', openCompareModal);
    $('#btn-close-compare').addEventListener('click', () => $('#compare-modal').classList.add('hidden'));
    $('#compare-modal').addEventListener('click', (e) => {
      if (e.target.id === 'compare-modal') $('#compare-modal').classList.add('hidden');
    });

    // CSV export
    $('#btn-export-csv').addEventListener('click', exportShortlistCsv);

    // Tab 3 events
    $('#btn-regenerate-prep').addEventListener('click', () => {
      const cand = state.candidates.find((c) => c.id === state.selectedCandidateId);
      if (cand) loadInterviewPrep(cand, true);
    });
    $$('.email-mode-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.emailMode = btn.dataset.emailMode;
        const cand = state.candidates.find((c) => c.id === state.selectedCandidateId);
        if (cand && state.prepCache[cand.id]) updateEmailDraft(cand, state.prepCache[cand.id]);
      });
    });
    $('#btn-copy-email').addEventListener('click', () => {
      const text = `Subject: ${$('#prep-email-subject').value}\n\n${$('#prep-email-body').value}`;
      copyText(text, 'Email copied & ready to send!');
    });
    $('#btn-copy-all-questions').addEventListener('click', () => {
      const prep = state.prepCache[state.selectedCandidateId];
      if (!prep?.questions) return;
      const text = prep.questions
        .map((q, i) => `Q${i + 1} [${q.category} | Probes: ${q.target_gap}]\n${q.question}\n- Great answer: ${q.what_good_looks_like}\n- Follow-up: ${q.follow_up_probe}`)
        .join('\n\n');
      copyText(text, 'All 3 interview questions copied!');
    });
  }

  document.addEventListener('DOMContentLoaded', () => {
    refreshIcons();
    initEvents();
    fetchApiStatus();
  });
})();
