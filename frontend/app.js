const API_PREFIX = '/api/v1';

const qs = (selector) => document.querySelector(selector);
const qsa = (selector) => Array.from(document.querySelectorAll(selector));

const HTML_ESCAPES = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
const escapeHtml = (value) => String(value ?? '').replace(/[&<>"']/g, (ch) => HTML_ESCAPES[ch]);

const iconSvg = (name) =>
  `<svg class="ico" aria-hidden="true"><use href="/assets/icons.svg#${escapeHtml(name)}"></use></svg>`;

const actionButton = (act, title, icon = '', kind = 'secondary', value = '') =>
  `<button type="button" class="${kind}" data-act="${act}" data-value="${escapeHtml(value)}">${icon ? iconSvg(icon) : ''}${escapeHtml(title)}</button>`;

const iconButton = (act, title, icon, value = '') =>
  `<button type="button" class="bare" title="${escapeHtml(title)}" aria-label="${escapeHtml(title)}" data-act="${act}" data-value="${escapeHtml(value)}">${iconSvg(icon)}</button>`;

const downloadLink = (url, title, icon = 'download', kind = 'secondary') =>
  `<a href="${escapeHtml(url)}" class="${kind}" download>${iconSvg(icon)}${escapeHtml(title)}</a>`;

const formatBytes = (bytes) =>
  bytes < 1000 ? `${bytes} B` : bytes < 1e6 ? `${(bytes / 1000).toFixed(1)} KB` : `${(bytes / 1e6).toFixed(1)} MB`;

const CHAT_TOOL = {
  id: 'chat',
  title: 'Chat with PDF',
  group: 'Inspect',
  icon: 'chat',
  description: 'Search text in your PDF and jump to matching pages.',
};

const QUICK_TOOL_IDS = ['compress', 'merge', 'edit', 'export', 'split', 'chat'];
const QUICK_BLURBS = {
  compress: 'Make file smaller',
  merge: 'Join PDFs together',
  edit: 'Change text on a page',
  export: 'Save as Word, images, or CSV',
  split: 'Break into single pages',
  chat: 'Ask questions about text',
};

const VIEW_TITLES = {
  home: 'Overview',
  tools: 'All tools',
  files: 'My files',
  history: 'Activity',
  workflows: 'Workflows',
  work: 'Document workspace',
};

const ACTIVITY_LABELS = {
  queued: 'Waiting',
  processing: 'Processing',
  review: 'Ready',
  completed: 'Completed',
  failed: 'Could not complete',
  cancelled: 'Cancelled',
};

const state = {
  user: null,
  authMode: 'login',
  authError: '',
  authBusy: false,
  view: 'home',
  files: [],
  tools: [],
  jobs: [],
  messages: [],
  recipes: [],
  ocr: false,
  active: '',
  version: '',
  versionPages: 0,
  page: 1,
  zoom: 1,
  tab: 'chat',
  preview: 'current',
  draft: '',
  mode: 'command',
  filter: 'All',
  search: '',
  sel: [],
  job: '',
  localReply: null,
  pendingTool: '',
  thread: crypto.randomUUID(),
  busy: false,
};

let toastTimer = 0;
let latestRender = 0;
let pollTimer = 0;
let modalPollTimer = 0;
let modalData = null;
let modalJobState = null;
let pickerOrder = [];
let dragId = '';
let focusBefore = null;
let pdfCache = null;
let pageRenderTask = null;

const dialog = qs('#dialog');
const activeFile = () => state.files.find((file) => file.id === state.active);
const docRef = (file) => ({ id: file.id, version: file.active });
const findTool = (id) => state.tools.find((item) => item.id === id);
const activeJob = () => state.jobs.find((item) => item.id === state.job);
const selectedDocuments = () => state.sel.map((id) => state.files.find((f) => f.id === id)).filter(Boolean);
const stepProgressText = (op) => findTool(op)?.progress || 'Processing PDF...';

function notify(message) {
  qs('#toast').textContent = message;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    qs('#toast').textContent = '';
  }, 6500);
}

function showDialogError(message) {
  const holder = qs('#dialog-error');
  if (holder) {
    holder.innerHTML = `<p class="auth-error" role="alert">${escapeHtml(message)}</p>`;
  } else {
    notify(message);
  }
}

async function api(path, method = 'GET', body) {
  const options = { method, headers: { 'X-DrivePDF': '1' } };
  if (body instanceof FormData) {
    options.body = body;
  } else if (body !== undefined) {
    options.headers['Content-Type'] = 'application/json';
    options.body = JSON.stringify(body);
  }
  const response = await fetch(API_PREFIX + path, options);
  if (!response.ok) {
    let detail;
    try {
      detail = (await response.json()).detail;
    } catch {
      detail = null;
    }
    const text =
      typeof detail === 'string'
        ? detail
        : Array.isArray(detail)
          ? detail.map((item) => item.msg).join('. ')
          : 'Unable to complete this request. Please try again.';
    if (response.status === 401 && !path.startsWith('/auth/')) {
      state.user = null;
      closeDialog();
      render();
    }
    const err = Error(text);
    err.status = response.status;
    throw err;
  }
  return response.json();
}

function openDialog(title, html, { wide = false } = {}) {
  clearTimeout(modalPollTimer);
  if (!dialog.open) focusBefore = document.activeElement;
  dialog.classList.toggle('wide', wide);
  qs('#dialog-content').innerHTML = `<div class="modalhead"><h2>${escapeHtml(title)}</h2>${iconButton('close', 'Close', 'close')}</div>${html}`;
  dialog.setAttribute('aria-label', title);
  if (!dialog.open) dialog.showModal();
}

function closeDialog() {
  clearTimeout(modalPollTimer);
  modalJobState = null;
  if (dialog.open) dialog.close();
}

dialog.addEventListener('close', () => {
  clearTimeout(modalPollTimer);
  modalJobState = null;
  if (focusBefore?.isConnected) focusBefore.focus();
});
dialog.addEventListener('click', (event) => {
  if (event.target === dialog) closeDialog();
});

async function refresh() {
  const data = await api('/workspace');
  Object.assign(state, {
    user: data.user,
    files: data.files,
    tools: data.tools,
    jobs: data.jobs,
    recipes: data.recipes,
    ocr: data.ocr,
    messages: data.messages.map((msg) => ({ ...msg, body: JSON.parse(msg.body) })),
  });
  state.sel = state.sel.filter((id) => state.files.some((file) => file.id === id));
}

function setActive(id) {
  if (state.active === id) return;
  state.active = id;
  state.page = 1;
  state.zoom = 1;
  state.preview = 'current';
  state.version = '';
  state.versionPages = 0;
  state.job = '';
  state.localReply = null;
  state.sel = id ? [id] : [];
}

function goto(view) {
  state.view = view;
  document.body.classList.remove('side-open');
  history.replaceState(null, '', '#' + view);
  render();
  window.scrollTo(0, 0);
}

function renderSidebarLists() {
  qs('#file-count').textContent = state.files.length || '';
  const recentFiles = state.files.slice(0, 4);
  const navContainer = qs('#recent-nav');
  navContainer.innerHTML = recentFiles.length
    ? `<div class="navlabel">Recent files</div>${recentFiles
        .map(
          (file) =>
            `<button class="recent-link" data-act="open" data-value="${file.id}">${iconSvg('text')}<span>${escapeHtml(file.name)}</span></button>`,
        )
        .join('')}`
    : '';

  const recentThreads = [];
  for (const msg of state.messages) {
    if (msg.role === 'user' && !recentThreads.some((item) => item.thread === msg.thread)) {
      recentThreads.push(msg);
    }
  }
  if (recentThreads.length) {
    navContainer.insertAdjacentHTML(
      'beforeend',
      '<div class="navlabel navlabel-spaced">Recent chats</div>' +
        recentThreads
          .slice(-4)
          .reverse()
          .map(
            (msg) =>
              `<button class="recent-link" data-act="thread" data-value="${escapeHtml(msg.thread)}">${iconSvg('message')}<span>${escapeHtml(msg.body.text)}</span></button>`,
          )
          .join(''),
    );
  }
}

function paperArt() {
  return (
    '<div class="paper-art" aria-hidden="true"><svg viewBox="0 0 235 150" fill="none">' +
    '<g transform="rotate(15 135 86)"><rect x="92" y="19" width="76" height="105" rx="6" fill="#D2C8F4" stroke="#AB99DF"/>' +
    '<path d="M102 40h50M102 49h40M102 58h45" stroke="#B8A8E7" stroke-width="3"/></g>' +
    '<g transform="rotate(-10 121 77)"><path d="M76 22q0-5 5-5h51l19 19v74q0 5-5 5H81q-5 0-5-5z" fill="#FBFAFF" stroke="#9D8ECD" stroke-width="1.5"/>' +
    '<path d="M132 17v17q0 3 3 3h16" fill="#E5DDF6" stroke="#AC9DD4"/>' +
    '<rect x="87" y="47" width="28" height="17" rx="3" fill="#7861C6"/>' +
    '<text x="92" y="59" font-size="9" font-weight="700" font-family="Arial" fill="white">PDF</text>' +
    '<path d="M87 75h48M87 82h42M87 89h47M87 96h27" stroke="#CDC4E4" stroke-width="2.8" stroke-linecap="round"/></g>' +
    '<path d="m168 97 12 4-6 3-2 8z" fill="#785BCD"/></svg></div>'
  );
}

function authPage() {
  const isSignup = state.authMode === 'signup';
  return (
    `<div class="auth-wrap"><section class="auth-card">` +
    `<h1>${isSignup ? 'Create account' : 'Sign in'}</h1>` +
    `<p class="auth-sub">${isSignup ? 'Create an account to save and edit your PDFs' : 'Sign in to open your PDF workspace'}</p>` +
    `<div class="auth-tabs" role="tablist" aria-label="Account options">` +
    `${actionButton('auth-mode', 'Sign in', '', 'tabbtn ' + (isSignup ? '' : 'active'), 'login')}` +
    `${actionButton('auth-mode', 'Create account', '', 'tabbtn ' + (isSignup ? 'active' : ''), 'signup')}</div>` +
    `${state.authError ? `<p class="auth-error" role="alert">${escapeHtml(state.authError)}</p>` : ''}` +
    `<form id="auth-form"><div class="fields">` +
    `${isSignup ? '<label class="fieldlabel">Name<input class="input" name="name" autocomplete="name" maxlength="60" required></label>' : ''}` +
    `<label class="fieldlabel">Email<input class="input" name="email" type="email" autocomplete="email" maxlength="120" required></label>` +
    `<label class="fieldlabel">Password<input class="input" name="password" type="password" autocomplete="${isSignup ? 'new-password' : 'current-password'}" ${isSignup ? 'minlength="8"' : ''} maxlength="72" required>${isSignup ? '<span class="hint">Use at least 8 characters</span>' : ''}</label>` +
    `</div><button class="primary auth-submit" type="submit" ${state.authBusy ? 'disabled' : ''}>${isSignup ? 'Create account' : 'Sign in'}</button></form>` +
    `<p class="auth-switch">${isSignup ? 'Already have an account?' : 'New here?'}<button type="button" data-act="auth-mode" data-value="${isSignup ? 'login' : 'signup'}">${isSignup ? 'Sign in' : 'Create account'}</button></p>` +
    `</section></div>`
  );
}

function composer() {
  const chips = state.view === 'work' ? selectedDocuments() : [];
  const placeholder =
    state.mode === 'question'
      ? 'Ask a question about this PDF'
      : 'Tell me what to do (e.g. Compress under 200 KB)';
  return (
    `<form id="composer" class="composer"><div class="chips">` +
    `${chips.length ? iconButton('attach-list', 'Choose files and order', 'files') : ''}` +
    `${chips.map((f) => `<span class="chip" title="${escapeHtml(f.name)}">${escapeHtml(f.name)}</span>`).join('')}` +
    `</div><label class="sr" for="prompt">Your message</label>` +
    `<textarea id="prompt" maxlength="1600" placeholder="${placeholder}">${escapeHtml(state.draft)}</textarea>` +
    `<div class="composebar">${actionButton('attach', 'Add files', 'attach', 'quiet')}${actionButton('choose-tools', 'Tools', 'sliders', 'quiet')}` +
    `<button class="send" type="submit" aria-label="Send message" ${state.busy ? 'disabled' : ''}>${iconSvg('send')}</button></div></form>`
  );
}

function toolCard(id, full = false) {
  const item = findTool(id) || CHAT_TOOL;
  return (
    `<button class="toolcard" data-act="tool" data-value="${id}">` +
    `<span class="tile t-${id}">${iconSvg(item.icon)}</span>` +
    `<span><strong>${escapeHtml(item.title)}</strong><small>${escapeHtml(full ? item.description : QUICK_BLURBS[id])}</small></span></button>`
  );
}

function emptyCard() {
  return (
    `<div class="empty-card"><div class="empty-pic" aria-hidden="true"><i class="mini-paper"></i></div>` +
    `<div><b>No files yet</b><p>Upload a PDF or image, or create a new one</p></div>` +
    `<div class="empty-actions">${actionButton('create', 'Create PDF', 'plus')}${actionButton('attach', 'Upload files', 'upload', 'primary')}</div></div>`
  );
}

function fileRows(files) {
  return files
    .map(
      (file) =>
        `<div class="file-row"><button class="file-open" data-act="open" data-value="${file.id}">` +
        `<span class="tile t-merge">${iconSvg('text')}</span>` +
        `<div><b>${escapeHtml(file.name)}</b><small>${file.pages} page${file.pages === 1 ? '' : 's'} · ${formatBytes(file.size)} · ${escapeHtml(file.label)}</small></div>` +
        `</button>${iconButton('filemenu', 'More actions for ' + file.name, 'more', file.id)}</div>`,
    )
    .join('');
}

function homePage() {
  return (
    `<div class="wrap"><section class="hero">${paperArt()}<div class="hero-head">` +
    `<h1>What can we do<br>with your <span>PDF?</span></h1><p>Upload a file and choose a tool or ask a question</p></div>${composer()}</section>` +
    `<div class="section-head"><h2>Quick tools</h2>${actionButton('tools', 'All tools', 'tools', 'linkbtn')}</div>` +
    `<div class="quick-grid">${QUICK_TOOL_IDS.map((id) => toolCard(id)).join('')}</div>` +
    `<div class="section-head"><h2>${state.files.length ? 'Recent files' : 'Your files'}</h2>` +
    `${state.files.length ? actionButton('files', 'View files', 'folder', 'linkbtn') : ''}</div>` +
    `${state.files.length ? fileRows(state.files.slice(0, 3)) : emptyCard()}</div>`
  );
}

function pageTitle(title, subtitle) {
  return `<div class="page-title"><h1>${escapeHtml(title)}</h1>${subtitle ? `<p>${escapeHtml(subtitle)}</p>` : ''}</div>`;
}

function renderToolCatalog(filter = state.filter, search = state.search) {
  const terms = search.toLowerCase().trim();
  const matches = state.tools
    .concat([CHAT_TOOL])
    .filter(
      (item) =>
        (filter === 'All' || item.group === filter) &&
        [item.title, item.description, item.group].join(' ').toLowerCase().includes(terms),
    )
    .map((item) => toolCard(item.id, true))
    .join('');
  return matches || '<p class="muted">No tools match your search</p>';
}

function toolsPage() {
  const groups = ['All', ...new Set(state.tools.map((item) => item.group))];
  return (
    `<div class="wrap">${pageTitle('All tools', 'Choose a tool')}` +
    `<label class="sr" for="tool-search">Search tools</label>` +
    `<input class="tools-search" id="tool-search" type="search" placeholder="Search tools" value="${escapeHtml(state.search)}">` +
    `<div class="filters">${groups.map((g) => actionButton('filter', g, '', 'pill ' + (state.filter === g ? 'active' : ''), g)).join('')}</div>` +
    `<div class="quick-grid catalog" id="tool-list">${renderToolCatalog()}</div></div>`
  );
}

function filesPage() {
  return (
    `<div class="wrap"><div class="between">${pageTitle('My files', 'Your saved PDFs')}` +
    `<div class="row wraprow">${actionButton('create', 'Create PDF', 'plus')}${actionButton('attach', 'Upload files', 'upload', 'primary')}</div></div>` +
    `${
      state.files.length
        ? `<label class="sr" for="file-search">Search files</label><input id="file-search" class="tools-search" type="search" placeholder="Search filenames"><div id="file-list">${fileRows(state.files)}</div>`
        : `<div class="empty">Upload a PDF or image to start</div>${emptyCard()}`
    }</div>`
  );
}

function activityPage() {
  const rows = state.jobs
    .map(
      (item) =>
        `<div class="job-row"><span class="tile">${iconSvg('history')}</span>` +
        `<div><b>${escapeHtml(item.steps.map((s) => findTool(s.op).title).join(' → '))}</b>` +
        `<small>${escapeHtml(item.files[0].name)} · ${new Date(item.created * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}</small></div>` +
        `<span class="status-tag">${escapeHtml(ACTIVITY_LABELS[item.status] || item.status)}</span>${actionButton('job-open', 'Open', '', 'quiet', item.id)}</div>`,
    )
    .join('');
  return `<div class="wrap">${pageTitle('Activity', 'Your past tasks and downloads')}${rows || '<div class="empty">Your past tasks will show up here</div>'}</div>`;
}

function workflowsPage() {
  const rows = state.recipes
    .map(
      (item) =>
        `<div class="job-row"><span class="tile">${iconSvg('workflow')}</span>` +
        `<div><b>${escapeHtml(item.name)}</b><small>${escapeHtml(JSON.parse(item.steps).map((s) => findTool(s.op).title).join(' → '))}</small></div>` +
        `<span class="spacer"></span>${actionButton('recipe', 'Run workflow', 'play', 'secondary', item.id)}</div>`,
    )
    .join('');
  return `<div class="wrap">${pageTitle('Workflows', 'Saved shortcuts you can run again')}${rows || '<div class="empty">Save a multi-step result from chat to reuse it later</div>'}</div>`;
}

function render() {
  const seq = ++latestRender;
  const signedIn = Boolean(state.user);
  document.body.classList.toggle('auth-only', !signedIn);
  qs('#theme').innerHTML = iconSvg(document.body.classList.contains('dark') ? 'sun' : 'moon');

  if (!signedIn) {
    document.title = `${state.authMode === 'signup' ? 'Create account' : 'Sign in'} · DrivePDF`;
    qs('#main').innerHTML = authPage();
    return;
  }

  qs('#user-name').textContent = state.user.name;
  qs('#user-email').textContent = state.user.email;
  document.title = `${VIEW_TITLES[state.view]} · DrivePDF`;
  qs('#section').textContent = VIEW_TITLES[state.view];
  renderSidebarLists();
  qsa('nav button').forEach((btn) => btn.classList.toggle('on', btn.dataset.act === state.view));

  const views = {
    home: homePage,
    tools: toolsPage,
    files: filesPage,
    history: activityPage,
    workflows: workflowsPage,
    work: workPage,
  };
  qs('#main').innerHTML = (views[state.view] || homePage)();
  if (state.view === 'work' && activeFile()) {
    drawPage(seq);
    const log = qs('.talklog');
    log.scrollTop = log.scrollHeight;
  }
}

function compressionSummaryHTML(out) {
  if (!out || out.input_size == null) return '';
  const orig = out.input_size;
  const comp = out.size;
  const saved = orig - comp;
  const pct = orig > 0 && saved > 0 ? Math.round((saved / orig) * 100) : 0;
  const reductionText = pct > 0 ? `${pct}% smaller` : 'Already at smallest size';

  let targetRow = '';
  if (out.target_bytes != null) {
    const targetText = out.target_met
      ? `Reached (under ${formatBytes(out.target_bytes)})`
      : `Could not reach ${formatBytes(out.target_bytes)} without further quality loss`;
    targetRow = `<div class="stat-row"><span>Target size</span><strong>${escapeHtml(targetText)}</strong></div>`;
  }

  return (
    `<div class="result-stats">` +
    `<div class="stat-row"><span>Original size</span><strong>${formatBytes(orig)}</strong></div>` +
    `<div class="stat-row"><span>Compressed size</span><strong>${formatBytes(comp)}</strong></div>` +
    `<div class="stat-row"><span>Reduction</span><strong>${escapeHtml(reductionText)}</strong></div>` +
    `${targetRow}</div>`
  );
}

function jobHTML() {
  const currentJob = activeJob();
  if (!currentJob) return '';
  const out = currentJob.outputs.at(-1);
  const running = ['queued', 'processing'].includes(currentJob.status);
  const currentStepOp = currentJob.steps[Math.min(currentJob.step, currentJob.steps.length - 1)]?.op;
  const title = currentJob.steps.map((s) => findTool(s.op).title).join(' → ');

  if (running) {
    const statusText = currentJob.status === 'queued' ? 'Starting...' : stepProgressText(currentStepOp);
    return (
      `<section class="jobbox" aria-live="polite"><b>${escapeHtml(title)}</b>` +
      `<div>${escapeHtml(statusText)}</div>` +
      `<div class="progress"><span></span></div>${actionButton('cancel-job', 'Cancel', 'stop', 'quiet')}</section>`
    );
  }

  if (['failed', 'cancelled'].includes(currentJob.status)) {
    return (
      `<section class="jobbox" aria-live="polite"><b>${escapeHtml(title)}</b>` +
      `<div class="small">${escapeHtml(currentJob.status === 'cancelled' ? 'Cancelled' : currentJob.error || 'Unable to complete this action.')}</div>` +
      `<div class="toolbar">${actionButton('dismiss-job', 'Dismiss', '', 'quiet')}</div></section>`
    );
  }

  const isPdf = out?.ext === 'pdf';
  const isTextReport = out?.ext === 'txt' && ['health', 'submission', 'fields'].includes(currentJob.steps.at(-1)?.op);
  const summaryHtml =
    out?.input_size != null
      ? compressionSummaryHTML(out)
      : isTextReport
        ? `<pre class="report-pre">${escapeHtml(out.note)}</pre>`
        : out
          ? `<p class="small">${out.pages} page${out.pages === 1 ? '' : 's'} · ${formatBytes(out.size)} · ${escapeHtml(out.ext.toUpperCase())}</p>`
          : '';

  if (currentJob.status === 'completed') {
    const fileId = currentJob.files[0]?.id;
    return (
      `<section class="jobbox" aria-live="polite"><b>${escapeHtml(title)}</b>` +
      `<div>Saved to version history</div>${summaryHtml}` +
      `<div class="toolbar">` +
      `${downloadLink(`${API_PREFIX}/jobs/${currentJob.id}/download`, 'Download')}` +
      `${fileId ? actionButton('rename', 'Rename', 'edit', 'secondary', fileId) : ''}` +
      `${actionButton('undo-job', 'Undo', 'undo', 'secondary', currentJob.id)}` +
      `${actionButton('dismiss-job', 'Continue editing', '', 'quiet')}` +
      `${currentJob.steps.length > 1 ? actionButton('save-job-workflow', 'Save shortcut', '', 'quiet', currentJob.id) : ''}` +
      `</div></section>`
    );
  }

  if (!isPdf) {
    return (
      `<section class="jobbox" aria-live="polite"><b>${escapeHtml(title)}</b>` +
      `<div>Your file is ready</div>${summaryHtml}` +
      `<div class="toolbar">` +
      `${downloadLink(`${API_PREFIX}/jobs/${currentJob.id}/download`, 'Download', 'download', 'primary')}` +
      `${actionButton('dismiss-job', 'Done', '', 'quiet')}` +
      `</div></section>`
    );
  }

  return (
    `<section class="jobbox" aria-live="polite"><b>${escapeHtml(title)}</b>` +
    `<div>Your file is ready — preview it on the right before saving</div>${summaryHtml}` +
    `<div class="toolbar">` +
    `${actionButton('approve', 'Save changes', 'check', 'primary')}` +
    `${actionButton('compare', 'Compare', 'compare')}` +
    `${downloadLink(`${API_PREFIX}/jobs/${currentJob.id}/download`, 'Download')}` +
    `${actionButton('cancel-job', 'Discard', '', 'quiet')}` +
    `</div></section>`
  );
}

function chatBubblesHTML() {
  const threadMessages = state.messages.filter((msg) => msg.thread === state.thread);
  const items = [];
  if (!threadMessages.length && !state.localReply) {
    const welcome =
      state.mode === 'question'
        ? 'Ask about any text in this PDF. Matching lines link straight to their page.'
        : 'Pick a tool or tell me what to change';
    items.push(`<div class="bubble"><b>DrivePDF</b><p>${welcome}</p></div>`);
  } else {
    for (const msg of threadMessages.slice(-14)) {
      // Earlier versions saved a temporary loading message as a permanent reply.
      if (msg.role === 'assistant' && msg.body.kind === 'plan' && msg.body.text === 'Working on it...') continue;
      const citations = (msg.body.citations || [])
        .map(
          (cite) =>
            `<button class="cite" data-act="cite" data-id="${escapeHtml(cite.id)}" data-version="${escapeHtml(cite.version)}" data-page="${cite.page}">` +
            `${iconSvg('book')} ${escapeHtml(cite.name)} · p. ${cite.page}<br>${escapeHtml(cite.text)}</button>`,
        )
        .join('');
      items.push(
        `<div class="bubble ${msg.role === 'user' ? 'user' : ''}"><b>${msg.role === 'user' ? 'You' : 'DrivePDF'}</b>${escapeHtml(msg.body.text || '')}${citations}</div>`,
      );
    }
  }
  if (state.localReply) {
    items.push(`<div class="bubble"><b>DrivePDF</b>${escapeHtml(state.localReply.text)}</div>`);
  }
  return items.join('');
}

function workPage() {
  const file = activeFile();
  if (!file) return homePage();
  const currentJob = activeJob();
  const hasPdfCandidate = currentJob?.outputs.at(-1)?.ext === 'pdf';
  const sourcePages = currentJob?.files[0]?.pages || file.pages;
  const pageCount =
    state.preview === 'compare' && hasPdfCandidate
      ? Math.max(sourcePages, currentJob.outputs.at(-1).pages)
      : state.preview === 'candidate' && hasPdfCandidate
        ? currentJob.outputs.at(-1).pages
        : state.versionPages || file.pages;

  return (
    `<div class="workspace"><div class="workhead"><div class="hgroup">${iconButton('home', 'Overview', 'back')}` +
    `<select id="active-file" aria-label="Active file">${state.files.map((f) => `<option value="${f.id}" ${f.id === file.id ? 'selected' : ''}>${escapeHtml(f.name)}</option>`).join('')}</select></div>` +
    `<div class="row">${actionButton('versions', 'Versions', 'history')}${downloadLink(`${API_PREFIX}/documents/${file.id}/download${state.version ? '?version=' + state.version : ''}`, 'Download')}</div></div>` +
    `<div class="mobtabs">${actionButton('tab', 'Chat', 'chat', 'tabbtn ' + (state.tab === 'chat' ? 'active' : ''), 'chat')}${actionButton('tab', 'Preview', 'eye', 'tabbtn ' + (state.tab === 'preview' ? 'active' : ''), 'preview')}</div>` +
    `<div class="panels" data-tab="${state.tab}"><section class="talk"><div class="panel-head"><h2>Document chat</h2>` +
    `<div class="row">${actionButton('mode', state.mode === 'question' ? 'Ask questions' : 'PDF tools', state.mode === 'question' ? 'search' : 'sliders', 'quiet')}</div></div>` +
    `<div class="talklog">${chatBubblesHTML()}${jobHTML()}${state.busy ? '<p class="small" role="status">Working on your request...</p>' : ''}</div>${composer()}</section>` +
    `<div id="splitter" class="splitter" role="separator" aria-label="Resize chat and preview" aria-orientation="vertical" tabindex="0"></div>` +
    `<section class="viewer"><div class="toolbar">${actionButton('view', 'Original', '', 'tabbtn ' + (state.preview === 'current' ? 'active' : ''), 'current')}` +
    `${hasPdfCandidate ? actionButton('view', 'Result', '', 'tabbtn ' + (state.preview === 'candidate' ? 'active' : ''), 'candidate') + actionButton('view', 'Compare', '', 'tabbtn ' + (state.preview === 'compare' ? 'active' : ''), 'compare') : ''}` +
    `<span class="spacer"></span>${iconButton('spanedit', 'Pick text to edit', 'edit')}${iconButton('zoomout', 'Zoom out', 'minus')}${iconButton('zoomin', 'Zoom in', 'plus')}</div>` +
    `<div class="sheetarea" id="sheetarea" aria-label="PDF preview"></div>` +
    `<div class="viewfoot">${iconButton('prev', 'Previous page', 'back')}<label>Page <input aria-label="Page number" id="page-num" type="number" value="${state.page}" min="1" max="${pageCount}"></label>` +
    `<span>of ${pageCount}</span>${iconButton('next', 'Next page', 'chevron')}<span>${Math.round(state.zoom * 100)}%</span></div></section></div></div>`
  );
}

async function drawPage(seq) {
  const file = activeFile();
  const sheetArea = qs('#sheetarea');
  const currentJob = activeJob();
  if (!sheetArea || !file) return;

  if (pageRenderTask) {
    pageRenderTask.cancel();
    pageRenderTask = null;
  }

  const version = state.preview === 'compare' && currentJob ? currentJob.files[0].version : state.version || file.active;
  const previewUrl = `${API_PREFIX}/documents/${file.id}/preview?version=${version}&page=${state.page}`;
  const jobUrl = currentJob ? `${API_PREFIX}/jobs/${currentJob.id}/preview?page=${state.page}` : '';
  const figureImg = (url, caption) =>
    `<figure style="width:${state.zoom * 100}%"><figcaption>${escapeHtml(caption)}</figcaption><img src="${escapeHtml(url)}" alt="${escapeHtml(caption)} on page ${state.page}"></figure>`;

  if (state.preview === 'compare') {
    const srcPages = currentJob.files[0].pages || file.pages;
    const resPages = currentJob.outputs.at(-1).pages;
    sheetArea.innerHTML =
      `<div class="compare-grid">` +
      `${state.page <= srcPages ? figureImg(previewUrl, 'Original file') : '<p class="small">No original page here</p>'}` +
      `${state.page <= resPages ? figureImg(jobUrl, 'Result') : '<p class="small">No result page here</p>'}</div>`;
    return;
  }

  if (state.preview === 'candidate' && currentJob) {
    sheetArea.innerHTML = figureImg(jobUrl, 'Result');
    return;
  }

  sheetArea.innerHTML = `<figure style="width:${state.zoom * 100}%"><canvas aria-label="Document page ${state.page}"></canvas></figure>`;
  const canvas = sheetArea.querySelector('canvas');
  const pdfUrl = `${API_PREFIX}/documents/${file.id}/download?version=${version}`;
  const pageNum = state.page;

  try {
    const pdfjs = await import('/vendor/pdfjs/pdf.min.mjs');
    if (seq !== latestRender) return;
    pdfjs.GlobalWorkerOptions.workerSrc = '/vendor/pdfjs/pdf.worker.min.mjs';

    if (pdfCache?.url !== pdfUrl) {
      if (pdfCache) pdfCache.loading.destroy().catch(() => {});
      pdfCache = {
        url: pdfUrl,
        loading: pdfjs.getDocument({
          url: pdfUrl,
          isEvalSupported: false,
          enableXfa: false,
          standardFontDataUrl: '/vendor/pdfjs/standard_fonts/',
          cMapUrl: '/vendor/pdfjs/cmaps/',
          cMapPacked: true,
          wasmUrl: '/vendor/pdfjs/wasm/',
          iccUrl: '/vendor/pdfjs/iccs/',
        }),
      };
    }

    const doc = await pdfCache.loading.promise;
    if (seq !== latestRender) return;
    const page = await doc.getPage(pageNum);
    if (seq !== latestRender) return;

    const viewport = page.getViewport({ scale: Math.min(2, 1500 / Math.max(1, page.view[2] - page.view[0])) });
    canvas.width = viewport.width;
    canvas.height = viewport.height;
    pageRenderTask = page.render({ canvasContext: canvas.getContext('2d'), viewport });
    await pageRenderTask.promise;
    pageRenderTask = null;
  } catch (err) {
    if (err?.name === 'RenderingCancelledException') return;
    if (seq === latestRender) sheetArea.innerHTML = figureImg(previewUrl, 'Document page');
  }
}

function fieldHTML(field, args) {
  const value = args?.[field.name] ?? field.default;
  const requiredAttr = field.name === 'kb' ? '' : 'required';
  const control =
    field.kind === 'select'
      ? `<select name="${field.name}">${field.choices
          .map((opt) => {
            const label = field.labels?.[opt] || opt;
            return `<option value="${escapeHtml(opt)}" ${String(opt) === String(value) ? 'selected' : ''}>${escapeHtml(label)}</option>`;
          })
          .join('')}</select>`
      : `<input name="${field.name}" class="input" type="${field.kind === 'number' ? 'number' : 'text'}" value="${escapeHtml(value)}" ${field.kind === 'number' ? `min="${field.min}" max="${field.max}" step="${field.name === 'kb' ? 'any' : '1'}"` : 'maxlength="500"'} ${requiredAttr}>`;
  return `<label class="fieldlabel">${escapeHtml(field.label)}${control}${field.hint ? `<span class="hint">${escapeHtml(field.hint)}</span>` : ''}</label>`;
}

function renderPickerList() {
  const list = qs('#pick-list');
  if (!list) return;
  const order = pickerOrder.concat(state.files.map((f) => f.id).filter((id) => !pickerOrder.includes(id)));
  list.innerHTML = order
    .map((id) => {
      const file = state.files.find((f) => f.id === id);
      return (
        `<div class="pickrow" draggable="true" data-doc="${id}"><label>` +
        `<input type="checkbox" data-pick="${id}" ${pickerOrder.includes(id) ? 'checked' : ''}>` +
        `<span class="ellipsis">${escapeHtml(file.name)}</span></label>` +
        `${iconButton('move-up', 'Move up', 'up', id)}${iconButton('move-down', 'Move down', 'down', id)}</div>`
      );
    })
    .join('');
}

function chooseTool(toolId, args = {}) {
  state.pendingTool = '';
  if (!state.files.length) {
    state.pendingTool = toolId;
    openDialog(
      findTool(toolId)?.title || 'Chat with PDF',
      `<p class="muted">Please add a PDF file first.</p><div class="modalfoot">${actionButton('create', 'Create PDF', 'plus')}${actionButton('attach', 'Upload files', 'upload', 'primary')}</div>`,
    );
    return;
  }
  if (!activeFile()) setActive(state.files[0].id);
  if (toolId === 'chat') {
    closeDialog();
    state.mode = 'question';
    goto('work');
    qs('#prompt')?.focus();
    return;
  }

  const spec = findTool(toolId);
  const selected = activeFile();
  modalData = { k: toolId, args };
  pickerOrder = spec.multi
    ? state.sel.length > 1
      ? [...state.sel]
      : [selected.id, ...state.files.filter((f) => f.id !== selected.id).map((f) => f.id)]
    : [selected.id];

  let fileSection = '';
  if (spec.multi) {
    fileSection = '<b>Select files in order</b><div id="pick-list"></div>';
  } else if (state.files.length === 1 || state.view === 'work') {
    fileSection =
      `<div class="file-summary"><b>${escapeHtml(selected.name)}</b>` +
      `<span>${formatBytes(selected.size)} · ${selected.pages} page${selected.pages === 1 ? '' : 's'}</span></div>` +
      `<input type="hidden" id="tool-file" value="${escapeHtml(selected.id)}">`;
  } else {
    fileSection =
      `<label class="fieldlabel">File<select id="tool-file">` +
      `${state.files.map((f) => `<option value="${f.id}" ${f.id === selected.id ? 'selected' : ''}>${escapeHtml(f.name)} (${formatBytes(f.size)})</option>`).join('')}</select></label>`;
  }

  const essentialFields = spec.fields.filter((f) => !f.advanced);
  const advancedFields = spec.fields.filter((f) => f.advanced);
  const advancedHtml = advancedFields.length
    ? `<details class="advanced"><summary>Advanced options</summary><div class="advanced-fields">${advancedFields.map((f) => fieldHTML(f, args)).join('')}</div></details>`
    : '';

  openDialog(
    spec.title,
    `<p class="muted">${escapeHtml(spec.description)}</p>` +
      `<form id="tool-form"><div class="fields">${fileSection}` +
      `${essentialFields.map((f) => fieldHTML(f, args)).join('')}` +
      `${toolId === 'edit' ? actionButton('choose-span', 'Pick text from page', 'text', 'quiet') : ''}` +
      `${advancedHtml}</div>` +
      `${toolId === 'merge' ? '<p class="hint">Drag files or use the arrows to set order</p>' : ''}` +
      `<div id="dialog-error"></div>` +
      `<div class="modalfoot">${actionButton('close', 'Cancel', '', 'quiet')}<button class="primary" type="submit">${escapeHtml(spec.action)}</button></div></form>`,
  );
  renderPickerList();
}

function renderModalJob() {
  if (!modalJobState || !dialog.open) return;
  const { job: currentJob, k } = modalJobState;
  const spec = findTool(k);
  const content = qs('#dialog-content');
  if (!content) return;

  if (['queued', 'processing'].includes(currentJob.status)) {
    const statusText = currentJob.status === 'queued' ? 'Starting...' : stepProgressText(k);
    content.innerHTML =
      `<div class="modalhead"><h2>${escapeHtml(spec.title)}</h2>${iconButton('close', 'Close', 'close')}</div>` +
      `<div class="dialog-status"><p>${escapeHtml(statusText)}</p><div class="progress"><span></span></div></div>` +
      `<div class="modalfoot">${actionButton('cancel-modal-job', 'Cancel', 'stop', 'quiet')}</div>`;
    return;
  }

  if (currentJob.status === 'failed' || currentJob.status === 'cancelled') {
    const message =
      currentJob.status === 'cancelled'
        ? 'Action cancelled.'
        : currentJob.error || 'Unable to process this PDF. Please try again.';
    content.innerHTML =
      `<div class="modalhead"><h2>${escapeHtml(spec.title)}</h2>${iconButton('close', 'Close', 'close')}</div>` +
      `<p class="auth-error" role="alert">${escapeHtml(message)}</p>` +
      `<div class="modalfoot">${actionButton('close', 'Close', '', 'quiet')}${actionButton('retry-modal-tool', 'Back to options', 'back', 'primary')}</div>`;
    return;
  }

  const out = currentJob.outputs.at(-1);
  const isPdf = out?.ext === 'pdf';
  const isTextReport = out?.ext === 'txt' && ['health', 'submission', 'fields'].includes(k);

  if (k === 'compress' && out) {
    content.innerHTML =
      `<div class="modalhead"><h2>Compression complete</h2>${iconButton('close', 'Close', 'close')}</div>` +
      `${compressionSummaryHTML(out)}` +
      `<div class="modalfoot">${downloadLink(`${API_PREFIX}/jobs/${currentJob.id}/download`, 'Download PDF', 'download', 'secondary')}` +
      `${actionButton('open-job-result', 'Open PDF', 'eye', 'primary', currentJob.id)}</div>`;
    return;
  }

  if (isPdf && out) {
    const srcFile = state.files.find((f) => f.id === currentJob.files[0]?.id);
    content.innerHTML =
      `<div class="modalhead"><h2>Your PDF is ready</h2>${iconButton('close', 'Close', 'close')}</div>` +
      `<div class="result-stats">` +
      `${srcFile ? `<div class="stat-row"><span>File</span><strong>${escapeHtml(srcFile.name)}</strong></div>` : ''}` +
      `<div class="stat-row"><span>Pages</span><strong>${out.pages}</strong></div>` +
      `<div class="stat-row"><span>Size</span><strong>${formatBytes(out.size)}</strong></div></div>` +
      `<div class="modalfoot">${downloadLink(`${API_PREFIX}/jobs/${currentJob.id}/download`, 'Download PDF', 'download', 'secondary')}` +
      `${actionButton('open-job-result', 'Open PDF', 'eye', 'primary', currentJob.id)}</div>`;
    return;
  }

  const bodyHtml = isTextReport
    ? `<pre class="report-pre">${escapeHtml(out.note)}</pre>`
    : `<div class="result-stats"><div class="stat-row"><span>Format</span><strong>${escapeHtml(out.ext.toUpperCase())}</strong></div>` +
      `<div class="stat-row"><span>Size</span><strong>${formatBytes(out.size)}</strong></div>` +
      `<div class="stat-row"><span>Pages</span><strong>${out.pages}</strong></div></div>`;

  content.innerHTML =
    `<div class="modalhead"><h2>${isTextReport ? escapeHtml(spec.title) : 'Your file is ready'}</h2>${iconButton('close', 'Close', 'close')}</div>` +
    `${bodyHtml}` +
    `<div class="modalfoot">${actionButton('close', 'Close', '', 'quiet')}` +
    `${downloadLink(`${API_PREFIX}/jobs/${currentJob.id}/download`, 'Download', 'download', 'primary')}</div>`;
}

async function startToolJob(k, args, ids) {
  const files = ids.map((id) => state.files.find((f) => f.id === id)).filter(Boolean);
  const refs = files.map(docRef);
  const createdJob = await api('/jobs', 'POST', {
    files: refs,
    steps: [{ op: k, args }],
    request_id: crypto.randomUUID(),
  });
  state.jobs = [createdJob, ...state.jobs.filter((item) => item.id !== createdJob.id)];
  modalJobState = { job: createdJob, k, args, ids };
  renderModalJob();
  pollModalJob();
}

function pollModalJob() {
  clearTimeout(modalPollTimer);
  if (!modalJobState || !dialog.open) return;
  const { job: currentJob } = modalJobState;
  if (!['queued', 'processing'].includes(currentJob.status)) return;

  modalPollTimer = setTimeout(async () => {
    try {
      const updated = await api('/jobs/' + currentJob.id);
      state.jobs = state.jobs.map((item) => (item.id === updated.id ? updated : item));
      if (!modalJobState || modalJobState.job.id !== updated.id) return;
      modalJobState.job = updated;
      renderModalJob();
      if (['queued', 'processing'].includes(updated.status)) pollModalJob();
    } catch (err) {
      showDialogError(err.message);
    }
  }, 400);
}

async function chooseSpan() {
  const form = qs('#tool-form');
  const docId = qs('#tool-file')?.value || activeFile().id;
  const pageNum = Number(form.elements.page.value);
  const file = state.files.find((f) => f.id === docId);
  const data = await api(`/documents/${docId}/spans?page=${pageNum}&version=${file.active}`);
  if (!data.spans.length) {
    showDialogError('No selectable text was found on this page.');
    return;
  }
  let select = qs('#spanlist');
  if (!select) {
    select = document.createElement('select');
    select.id = 'spanlist';
    select.setAttribute('aria-label', 'Pick text from page');
    form.querySelector('.fields').append(select);
  }
  select.innerHTML =
    '<option value="">Pick text from page</option>' +
    data.spans.map((span) => `<option value="${escapeHtml(span)}">${escapeHtml(span.slice(0, 90))}</option>`).join('');
  select.focus();
}

async function executeStepsInWorkspace(steps, ids) {
  setActive(ids[0]);
  state.sel = ids;
  state.version = '';
  state.versionPages = 0;
  state.localReply = null;
  state.mode = 'command';
  state.tab = 'chat';

  const refs = selectedDocuments().map(docRef);
  const createdJob = await api('/jobs', 'POST', {
    files: refs,
    steps,
    request_id: crypto.randomUUID(),
  });
  state.jobs = [createdJob, ...state.jobs.filter((item) => item.id !== createdJob.id)];
  state.job = createdJob.id;
  state.preview = 'current';
  goto('work');
  pollWorkspaceJob();
}

async function sendMessage() {
  if (state.busy) return;
  state.draft = (qs('#prompt')?.value || '').trim();
  if (!state.draft) {
    notify('Enter a message or choose a tool.');
    return;
  }
  if (!activeFile()) {
    if (state.files.length) {
      setActive(state.files[0].id);
    } else {
      openDialog(
        'Add a PDF',
        `<p class="muted">Please upload or create a PDF before sending a message.</p><div class="modalfoot">${actionButton('create', 'Create PDF', 'plus')}${actionButton('attach', 'Upload files', 'upload', 'primary')}</div>`,
      );
      return;
    }
  }

  state.busy = true;
  state.localReply = null;
  state.tab = 'chat';
  state.view = 'work';
  render();

  try {
    const out = await api('/chat', 'POST', {
      text: state.draft,
      files: selectedDocuments().map(docRef),
      thread: state.thread,
      mode: state.mode,
    });
    await refresh();
    state.draft = '';
    if (out.kind === 'plan') {
      const createdJob = await api('/jobs', 'POST', {
        files: out.files,
        steps: out.steps,
        request_id: crypto.randomUUID(),
      });
      state.jobs = [createdJob, ...state.jobs.filter((item) => item.id !== createdJob.id)];
      state.job = createdJob.id;
      state.preview = 'current';
      pollWorkspaceJob();
    }
  } catch (err) {
    state.localReply = { text: err.message };
  } finally {
    state.busy = false;
    render();
  }
}

function pollWorkspaceJob() {
  clearTimeout(pollTimer);
  const currentJob = activeJob();
  if (!currentJob || !['queued', 'processing'].includes(currentJob.status)) return;
  pollTimer = setTimeout(async () => {
    try {
      const updated = await api('/jobs/' + currentJob.id);
      state.jobs = state.jobs.map((item) => (item.id === updated.id ? updated : item));
      if (state.job !== updated.id) return;
      const changed = updated.status !== currentJob.status || updated.step !== currentJob.step;
      if (changed && state.view === 'work') {
        if (updated.status === 'review' && updated.outputs.at(-1)?.ext === 'pdf') {
          state.preview = 'candidate';
          state.page = 1;
        }
        render();
      }
      pollWorkspaceJob();
    } catch (err) {
      notify(err.message);
    }
  }, 450);
}

async function openFile(id) {
  setActive(id);
  state.version = '';
  state.versionPages = 0;
  state.tab = 'chat';
  goto('work');
}

async function handleAfterUpload(ids) {
  await refresh();
  closeDialog();
  if (ids.length) {
    setActive(ids[0]);
    state.sel = [...new Set(ids)];
    state.tab = 'chat';
    state.version = '';
    state.versionPages = 0;
  }
  goto('work');
  if (state.pendingTool) {
    const pending = state.pendingTool;
    state.pendingTool = '';
    chooseTool(pending);
  }
}

async function uploadFiles(fileList) {
  const uploadedIds = [];
  let errorMsg = '';
  for (const [index, file] of [...fileList].entries()) {
    try {
      if (file.size > 24 * 1024 ** 2) throw Error('Files must be under 24 MB.');
      notify(`Uploading ${index + 1} of ${fileList.length} · ${file.name}`);
      const formData = new FormData();
      formData.append('file', file);
      const data = await api('/documents', 'POST', formData);
      uploadedIds.push(data.id);
    } catch (err) {
      errorMsg = `${file.name} — ${err.message}`;
      break;
    }
  }
  if (uploadedIds.length) await handleAfterUpload(uploadedIds);
  notify(errorMsg || `${uploadedIds.length} file${uploadedIds.length === 1 ? '' : 's'} ready.`);
}

function openSettings() {
  openDialog(
    'Settings',
    `<div class="fields"><div class="between"><div><b>${escapeHtml(state.user.name)}</b><p class="small">${escapeHtml(state.user.email)}</p></div>${actionButton('logout', 'Sign out', 'logout', 'secondary')}</div>` +
      `<div><b>Saved files</b><p class="small">Open saved documents in My files and saved workflows in Workflows.</p></div>` +
      `<div class="between"><span>Theme</span>${actionButton('theme', 'Switch theme', 'sun')}</div>` +
      `<div><b>Merge in browser</b><p class="small">Combine local PDFs without uploading them</p>${actionButton('private', 'Choose local PDFs', 'lock', 'secondary')}</div></div>` +
      `<div class="modalfoot">${actionButton('clear', 'Delete account', 'remove', 'danger')}</div>`,
  );
}

async function openVersions() {
  const file = activeFile();
  const data = await api(`/documents/${file.id}/versions`);
  openDialog(
    'Version history',
    data.versions
      .map(
        (ver) =>
          `<div class="job-row"><div><b>${escapeHtml(ver.label)} ${ver.id === data.active ? '· Current' : ''}</b>` +
          `<small>${ver.pages} page${ver.pages === 1 ? '' : 's'} · ${formatBytes(ver.size)}</small></div><span class="spacer"></span>` +
          `${ver.id === data.active ? '' : actionButton('restore', 'Restore', 'undo', 'secondary', ver.id)}</div>`,
      )
      .join(''),
  );
}

async function logout() {
  await api('/auth/logout', 'POST');
  clearTimeout(pollTimer);
  clearTimeout(modalPollTimer);
  if (pageRenderTask) {
    pageRenderTask.cancel();
    pageRenderTask = null;
  }
  if (pdfCache) {
    pdfCache.loading.destroy().catch(() => {});
    pdfCache = null;
  }
  Object.assign(state, {
    user: null,
    authMode: 'login',
    authError: '',
    files: [],
    jobs: [],
    messages: [],
    recipes: [],
    active: '',
    sel: [],
    job: '',
    localReply: null,
    draft: '',
    pendingTool: '',
  });
  closeDialog();
  document.body.classList.remove('side-open');
  render();
}

async function handleAction(act, value, element) {
  switch (act) {
    case 'auth-mode':
      state.authMode = value;
      state.authError = '';
      render();
      break;
    case 'logout':
      await logout();
      break;
    case 'menu':
      if (matchMedia('(max-width:850px)').matches) {
        document.body.classList.toggle('side-open');
      } else {
        document.body.classList.toggle('collapsed');
        localStorage.setItem('drivepdf-side', document.body.classList.contains('collapsed') ? 'closed' : 'open');
      }
      break;
    case 'theme':
      document.body.classList.toggle('dark');
      localStorage.setItem('drivepdf-theme', document.body.classList.contains('dark') ? 'dark' : 'light');
      render();
      break;
    case 'home':
    case 'tools':
    case 'files':
    case 'history':
    case 'workflows':
      closeDialog();
      goto(act);
      break;
    case 'choose-tools':
      openDialog(
        'Choose a tool',
        `<label class="sr" for="palette-search">Search tools</label><input class="tools-search" id="palette-search" placeholder="Search tools"><div class="quick-grid catalog" id="palette">${renderToolCatalog('All', '')}</div>`,
        { wide: true },
      );
      qs('#palette-search').focus();
      break;
    case 'close':
      closeDialog();
      break;
    case 'new':
      closeDialog();
      setActive('');
      state.thread = crypto.randomUUID();
      state.draft = '';
      state.job = '';
      state.localReply = null;
      state.mode = 'command';
      goto('home');
      qs('#prompt')?.focus();
      break;
    case 'attach':
      qs('#uploads').click();
      break;
    case 'settings':
      openSettings();
      break;
    case 'create':
      openDialog(
        'Create a PDF',
        `<form id="create-form"><div class="fields"><label class="fieldlabel">Style<select name="template"><option>Report</option><option>Letter</option><option>Study notes</option></select></label><label class="fieldlabel">Title<input class="input" name="title" maxlength="100" required></label><label class="fieldlabel">Text<textarea class="field" rows="8" maxlength="16000" name="body" required></textarea></label></div><div id="dialog-error"></div><div class="modalfoot">${actionButton('close', 'Cancel', '', 'quiet')}<button class="primary">Create PDF</button></div></form>`,
      );
      break;
    case 'protect':
      openDialog(
        'Protect PDF',
        `<form id="protect-form" data-id="${escapeHtml(value)}"><label class="fieldlabel">Password<input class="input" name="pw" type="password" autocomplete="new-password" minlength="8" maxlength="40" required></label><p class="hint">Use 8–40 letters, numbers, or symbols. Keep a copy of this password.</p><div id="dialog-error"></div><div class="modalfoot">${actionButton('close', 'Cancel', '', 'quiet')}<button class="primary">Protect PDF</button></div></form>`,
      );
      break;
    case 'filter':
      state.filter = value;
      render();
      break;
    case 'tool':
      chooseTool(value);
      break;
    case 'open':
      await openFile(value);
      break;
    case 'filemenu': {
      const file = state.files.find((f) => f.id === value);
      openDialog(
        file.name,
        `<div class="fields">${actionButton('openmenu', 'Open file', 'eye', 'secondary', file.id)}${downloadLink(`${API_PREFIX}/documents/${file.id}/download`, 'Download PDF')}${actionButton('protect', 'Protect PDF', 'lock', 'secondary', file.id)}${actionButton('rename', 'Rename', 'edit', 'secondary', file.id)}${actionButton('delete', 'Delete file', 'remove', 'danger', file.id)}</div>`,
      );
      break;
    }
    case 'openmenu':
      closeDialog();
      await openFile(value);
      break;
    case 'rename': {
      const file = state.files.find((f) => f.id === value);
      openDialog(
        'Rename file',
        `<form id="rename-form" data-id="${file.id}"><label class="fieldlabel">File name<input class="input" name="name" value="${escapeHtml(file.name)}" maxlength="140" required></label><div id="dialog-error"></div><div class="modalfoot">${actionButton('close', 'Cancel', '', 'quiet')}<button class="primary">Save name</button></div></form>`,
      );
      break;
    }
    case 'delete':
      openDialog(
        'Delete this file?',
        `<p class="muted">This deletes the file and all its saved versions permanently.</p><div class="modalfoot">${actionButton('close', 'Cancel', '', 'quiet')}${actionButton('delete-confirm', 'Delete file', 'remove', 'danger', value)}</div>`,
      );
      break;
    case 'delete-confirm':
      await api('/documents/' + value, 'DELETE');
      closeDialog();
      if (state.active === value) setActive('');
      await refresh();
      goto('files');
      break;
    case 'clear':
      openDialog(
        'Delete your account?',
        `<p class="muted">This permanently deletes your account, uploaded files, and history.</p><div class="modalfoot">${actionButton('close', 'Cancel', '', 'quiet')}${actionButton('clear-confirm', 'Delete account', 'remove', 'danger')}</div>`,
      );
      break;
    case 'clear-confirm':
      await api('/workspace', 'DELETE');
      location.replace('/');
      break;
    case 'attach-list':
      pickerOrder = state.sel.slice();
      openDialog(
        'Choose files',
        `<p class="small">Select the files in the order you want to use them.</p><div id="pick-list"></div><div id="dialog-error"></div><div class="modalfoot">${actionButton('close', 'Cancel', '', 'quiet')}${actionButton('picks-done', 'Use files', 'check', 'primary')}</div>`,
      );
      renderPickerList();
      break;
    case 'picks-done':
      if (!pickerOrder.length) throw Error('Please select at least one file.');
      setActive(pickerOrder[0]);
      state.sel = pickerOrder.slice();
      closeDialog();
      render();
      break;
    case 'move-up':
    case 'move-down': {
      const idx = pickerOrder.indexOf(value);
      const targetIdx = idx + (act === 'move-up' ? -1 : 1);
      if (idx >= 0 && targetIdx >= 0 && targetIdx < pickerOrder.length) {
        [pickerOrder[idx], pickerOrder[targetIdx]] = [pickerOrder[targetIdx], pickerOrder[idx]];
        renderPickerList();
      }
      break;
    }
    case 'choose-span':
      await chooseSpan();
      break;
    case 'spanedit': {
      if (state.preview !== 'current' || (state.version && state.version !== activeFile().active)) {
        throw Error('Switch to Original view before selecting text.');
      }
      const file = activeFile();
      const pageNum = state.page;
      const seq = latestRender;
      const data = await api(`/documents/${file.id}/spans?page=${pageNum}&version=${file.active}`);
      if (seq !== latestRender) break;
      const figure = qs('#sheetarea figure');
      if (!data.spans.length || !figure) throw Error('No selectable text was found on this page.');
      figure.querySelector('.regions')?.remove();
      const overlay = document.createElement('div');
      overlay.className = 'regions';
      figure.style.position = 'relative';
      data.spans.forEach((spanText, idx) => {
        const [x, y, w, h] = data.regions[idx];
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.title = spanText;
        btn.setAttribute('aria-label', 'Edit ' + spanText);
        btn.style.cssText = `left:${100 * x}%;top:${100 * y}%;width:${100 * w}%;height:${100 * h}%`;
        btn.onclick = () => chooseTool('edit', { page: pageNum, old: spanText });
        overlay.append(btn);
      });
      figure.append(overlay);
      notify('Click any highlighted text to edit it.');
      break;
    }
    case 'cancel-modal-job':
      if (modalJobState) {
        await api(`/jobs/${modalJobState.job.id}/cancel`, 'POST');
        modalJobState.job.status = 'cancelled';
        renderModalJob();
      }
      break;
    case 'retry-modal-tool':
      if (modalJobState) {
        const { k, args, ids } = modalJobState;
        modalJobState = null;
        if (ids.length) {
          setActive(ids[0]);
          state.sel = ids;
        }
        chooseTool(k, args);
      }
      break;
    case 'open-job-result': {
      const targetJob = state.jobs.find((j) => j.id === value);
      closeDialog();
      if (targetJob) {
        setActive(targetJob.files[0].id);
        state.job = targetJob.id;
        state.page = 1;
        state.preview = targetJob.outputs.at(-1)?.ext === 'pdf' ? 'candidate' : 'current';
        goto('work');
      }
      break;
    }
    case 'mode':
      state.mode = state.mode === 'command' ? 'question' : 'command';
      render();
      qs('#prompt')?.focus();
      break;
    case 'thread': {
      const msg = state.messages.filter((m) => m.thread === value).at(-1);
      state.thread = value;
      const docId = msg?.body.files?.[0]?.id || msg?.body.citations?.[0]?.id || state.files[0]?.id;
      if (docId) {
        setActive(docId);
        state.job = '';
        goto('work');
      }
      break;
    }
    case 'tab':
      state.tab = value;
      render();
      break;
    case 'view':
      state.preview = value;
      state.page = 1;
      render();
      break;
    case 'prev':
    case 'next': {
      const maxPage = Number(qs('#page-num')?.max || 1);
      state.page = Math.min(maxPage, Math.max(1, state.page + (act === 'next' ? 1 : -1)));
      render();
      break;
    }
    case 'zoomout':
    case 'zoomin':
      state.zoom = Math.min(2.5, Math.max(0.5, state.zoom + (act === 'zoomin' ? 0.25 : -0.25)));
      render();
      break;
    case 'cite': {
      setActive(element.dataset.id);
      state.version = element.dataset.version;
      const versions = await api('/documents/' + state.active + '/versions');
      state.versionPages = versions.versions.find((v) => v.id === state.version)?.pages || activeFile().pages;
      state.page = Number(element.dataset.page);
      state.preview = 'current';
      state.tab = 'preview';
      render();
      break;
    }
    case 'job-open': {
      const item = state.jobs.find((j) => j.id === value);
      setActive(item.files[0].id);
      state.job = item.id;
      state.page = 1;
      state.preview = item.outputs.at(-1)?.ext === 'pdf' ? 'candidate' : 'current';
      goto('work');
      pollWorkspaceJob();
      break;
    }
    case 'cancel-job':
      if (activeJob()) {
        await api('/jobs/' + state.job + '/cancel', 'POST');
        state.preview = 'current';
        await refresh();
        render();
      }
      break;
    case 'dismiss-job':
      state.job = '';
      state.preview = 'current';
      render();
      qs('#prompt')?.focus();
      break;
    case 'approve':
      if (activeJob()) {
        await api('/jobs/' + state.job + '/approve', 'POST');
        await refresh();
        state.version = '';
        state.versionPages = 0;
        state.preview = 'current';
        state.page = 1;
        render();
        notify('Changes saved.');
      }
      break;
    case 'undo-job': {
      const doneJob = state.jobs.find((j) => j.id === value);
      const prevFile = doneJob?.files[0];
      if (prevFile) {
        await api(`/documents/${prevFile.id}/restore/${prevFile.version}`, 'POST');
        await refresh();
        state.version = '';
        state.versionPages = 0;
        state.job = '';
        state.preview = 'current';
        state.page = 1;
        render();
        notify('Restored previous version.');
      }
      break;
    }
    case 'compare':
      state.preview = 'compare';
      state.page = 1;
      state.tab = 'preview';
      render();
      break;
    case 'versions':
      await openVersions();
      break;
    case 'restore':
      await api(`/documents/${activeFile().id}/restore/${value}`, 'POST');
      await refresh();
      state.version = '';
      state.versionPages = 0;
      state.job = '';
      state.preview = 'current';
      state.page = 1;
      closeDialog();
      render();
      notify('Version restored.');
      break;
    case 'save-job-workflow': {
      const item = state.jobs.find((j) => j.id === value);
      if (item) {
        modalData = { workflowSteps: item.steps };
        openDialog(
          'Save shortcut',
          `<form id="save-form"><label class="fieldlabel">Shortcut name<input autofocus class="input" name="name" maxlength="80" required></label><div id="dialog-error"></div><div class="modalfoot">${actionButton('close', 'Cancel', '', 'quiet')}<button class="primary">Save shortcut</button></div></form>`,
        );
      }
      break;
    }
    case 'recipe': {
      if (!state.files.length) throw Error('Please upload a PDF file first.');
      const steps = JSON.parse(state.recipes.find((r) => r.id === value).steps);
      pickerOrder = ['merge', 'insert'].includes(steps[0].op)
        ? state.files.map((f) => f.id)
        : [activeFile()?.id || state.files[0].id];
      modalData = { steps };
      openDialog(
        'Choose files',
        `<div id="pick-list"></div><div id="dialog-error"></div><div class="modalfoot">${actionButton('close', 'Cancel', '', 'quiet')}${actionButton('recipe-plan', 'Run workflow', 'play', 'primary')}</div>`,
      );
      renderPickerList();
      break;
    }
    case 'recipe-plan':
      if (!pickerOrder.length || (['merge', 'insert'].includes(modalData.steps[0].op) ? pickerOrder.length < 2 : pickerOrder.length !== 1)) {
        throw Error('Please select the required number of files.');
      }
      closeDialog();
      await executeStepsInWorkspace(modalData.steps, pickerOrder.slice());
      break;
    case 'private':
      openDialog(
        'Merge in browser',
        `<p class="small">Select PDFs in order. They are combined locally in your browser without uploading.</p><form id="private-form"><div class="fields"><input class="input" type="file" name="pdfs" accept="application/pdf" multiple required></div><div id="dialog-error"></div><div class="modalfoot">${actionButton('close', 'Cancel', '', 'quiet')}<button class="primary">Merge PDFs</button></div></form>`,
      );
      break;
  }
}

document.addEventListener('click', async (event) => {
  const trigger = event.target.closest('[data-act]');
  if (!trigger) return;
  event.preventDefault();
  if (trigger.disabled) return;
  try {
    await handleAction(trigger.dataset.act, trigger.dataset.value, trigger);
  } catch (err) {
    if (dialog.open) showDialogError(err.message);
    else notify(err.message);
  }
});

document.addEventListener('submit', async (event) => {
  event.preventDefault();
  const form = event.target;
  try {
    if (form.id === 'auth-form') {
      state.authError = '';
      state.authBusy = true;
      const body = Object.fromEntries(new FormData(form));
      const endpoint = state.authMode === 'signup' ? '/auth/signup' : '/auth/login';
      try {
        await api(endpoint, 'POST', body);
        await refresh();
        state.view = 'home';
        state.authBusy = false;
        render();
      } catch (err) {
        state.authBusy = false;
        state.authError = err.message;
        render();
      }
      return;
    }
    if (form.id === 'composer') {
      await sendMessage();
      return;
    }
    if (form.id === 'tool-form') {
      const { k } = modalData;
      const spec = findTool(k);
      const args = {};
      for (const field of spec.fields) {
        const val = form.elements[field.name].value;
        if (val !== '' || field.name !== 'kb') args[field.name] = val;
      }
      const ids = spec.multi ? pickerOrder.slice() : [qs('#tool-file').value];
      if (spec.multi && ids.length < 2) throw Error('Please select at least two PDF files.');
      await startToolJob(k, args, ids);
      return;
    }
    if (form.id === 'create-form') {
      const created = await api('/documents/create', 'POST', Object.fromEntries(new FormData(form)));
      await handleAfterUpload([created.id]);
      return;
    }
    if (form.id === 'protect-form') {
      const file = state.files.find((f) => f.id === form.dataset.id);
      const response = await fetch(`${API_PREFIX}/documents/${file.id}/protect`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-DrivePDF': '1' },
        body: JSON.stringify({ version: file.active, password: form.elements.pw.value }),
      });
      form.elements.pw.value = '';
      if (!response.ok) throw Error('Could not protect this PDF. Check your password length.');
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement('a');
      link.href = url;
      link.download = file.name.replace(/\.pdf$/i, '') + '-protected.pdf';
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 30000);
      closeDialog();
      notify('Protected PDF downloaded.');
      return;
    }
    if (form.id === 'save-form') {
      await api('/workflows', 'POST', { name: form.elements.name.value, steps: modalData.workflowSteps });
      await refresh();
      closeDialog();
      notify('Shortcut saved.');
      return;
    }
    if (form.id === 'rename-form') {
      await api('/documents/' + form.dataset.id, 'PATCH', { name: form.elements.name.value });
      await refresh();
      closeDialog();
      render();
      return;
    }
    if (form.id === 'private-form') {
      const files = [...form.elements.pdfs.files];
      if (files.length < 2 || files.length > 16 || files.some((f) => f.size > 24 * 1024 ** 2)) {
        throw Error('Please choose 2 to 16 PDFs, up to 24 MB each.');
      }
      if (!window.PDFLib) {
        await new Promise((resolve, reject) => {
          const script = document.createElement('script');
          script.src = '/vendor/pdf-lib/pdf-lib.min.js';
          script.onload = resolve;
          script.onerror = reject;
          document.head.append(script);
        });
      }
      const merged = await PDFLib.PDFDocument.create();
      for (const file of files) {
        const input = await PDFLib.PDFDocument.load(await file.arrayBuffer());
        if (merged.getPageCount() + input.getPageCount() > 300) throw Error('Please choose at most 300 pages total.');
        for (const page of await merged.copyPages(input, input.getPageIndices())) merged.addPage(page);
      }
      const url = URL.createObjectURL(new Blob([await merged.save()], { type: 'application/pdf' }));
      const link = document.createElement('a');
      link.href = url;
      link.download = 'merged.pdf';
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 30000);
      closeDialog();
      notify('Merged PDF downloaded.');
    }
  } catch (err) {
    if (dialog.open) showDialogError(err.message);
    else notify(err.message);
  }
});

document.addEventListener('input', (event) => {
  if (event.target.id === 'prompt') state.draft = event.target.value;
  if (event.target.id === 'tool-search') {
    state.search = event.target.value;
    qs('#tool-list').innerHTML = renderToolCatalog();
  }
  if (event.target.id === 'palette-search') {
    qs('#palette').innerHTML = renderToolCatalog('All', event.target.value);
  }
  if (event.target.id === 'file-search') {
    const query = event.target.value.toLowerCase();
    qs('#file-list').innerHTML = fileRows(state.files.filter((f) => f.name.toLowerCase().includes(query)));
  }
});

document.addEventListener('change', async (event) => {
  try {
    if (event.target.id === 'uploads') {
      const list = [...event.target.files];
      event.target.value = '';
      if (list.length) await uploadFiles(list);
    }
    if (event.target.id === 'active-file') await openFile(event.target.value);
    if (event.target.id === 'spanlist') qs('#tool-form').elements.old.value = event.target.value;
    if (event.target.id === 'page-num') {
      state.page = Math.max(1, Math.min(Number(event.target.max), parseInt(event.target.value, 10) || 1));
      render();
    }
    if (event.target.dataset.pick) {
      const docId = event.target.dataset.pick;
      pickerOrder = pickerOrder.filter((id) => id !== docId);
      if (event.target.checked) pickerOrder.push(docId);
      renderPickerList();
    }
  } catch (err) {
    if (dialog.open) showDialogError(err.message);
    else notify(err.message);
  }
});

document.addEventListener('keydown', (event) => {
  if (event.target.id === 'prompt' && event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    sendMessage().catch((err) => notify(err.message));
  }
  if (state.user && (event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
    event.preventDefault();
    handleAction('choose-tools');
  }
  if (event.target.id === 'splitter' && ['ArrowLeft', 'ArrowRight'].includes(event.key)) {
    event.preventDefault();
    const current = parseFloat(localStorage.getItem('drivepdf-split')) || 43;
    setSplit(current + (event.key === 'ArrowRight' ? 2 : -2));
  }
  if (event.key === 'Escape') document.body.classList.remove('side-open');
});

function setSplit(percent) {
  const clamped = Math.min(65, Math.max(32, percent));
  document.documentElement.style.setProperty('--chat', clamped + '%');
  localStorage.setItem('drivepdf-split', clamped);
}

document.addEventListener('pointerdown', (event) => {
  if (event.target.id !== 'splitter') return;
  const rect = qs('.panels').getBoundingClientRect();
  const handle = event.target;
  handle.setPointerCapture(event.pointerId);
  handle.onpointermove = (moveEvent) => setSplit(((moveEvent.clientX - rect.x) / rect.width) * 100);
  handle.onpointerup = handle.onpointercancel = () => {
    handle.onpointermove = null;
    handle.onpointerup = null;
    handle.onpointercancel = null;
  };
});

document.addEventListener('dragstart', (event) => {
  dragId = event.target.closest('[data-doc]')?.dataset.doc || '';
});
document.addEventListener('dragover', (event) => {
  if (state.user && (dragId || event.dataTransfer.types.includes('Files'))) {
    event.preventDefault();
    if (!dragId) qs('#main').classList.add('dropzone');
  }
});
document.addEventListener('dragleave', (event) => {
  if (!event.relatedTarget) qs('#main').classList.remove('dropzone');
});
document.addEventListener('drop', async (event) => {
  if (!state.user) return;
  event.preventDefault();
  qs('#main').classList.remove('dropzone');
  const targetDoc = event.target.closest('[data-doc]')?.dataset.doc;
  if (dragId && targetDoc && pickerOrder.includes(dragId) && pickerOrder.includes(targetDoc)) {
    const idx = pickerOrder.indexOf(targetDoc);
    pickerOrder = pickerOrder.filter((id) => id !== dragId);
    pickerOrder.splice(idx, 0, dragId);
    renderPickerList();
  } else if (event.dataTransfer.files.length) {
    try {
      await uploadFiles(event.dataTransfer.files);
    } catch (err) {
      notify(err.message);
    }
  }
  dragId = '';
});
document.addEventListener('dragend', () => {
  dragId = '';
});

document.addEventListener('paste', async (event) => {
  if (state.user && event.clipboardData.files.length) {
    event.preventDefault();
    try {
      await uploadFiles(event.clipboardData.files);
    } catch (err) {
      notify(err.message);
    }
  }
});

window.addEventListener('hashchange', () => {
  if (!state.user) return;
  const view = location.hash.slice(1);
  if (view in VIEW_TITLES) {
    state.view = view === 'work' && !activeFile() ? 'home' : view;
    render();
  }
});

async function boot() {
  qsa('[data-icon]').forEach((el) => {
    el.outerHTML = iconSvg(el.dataset.icon);
  });
  document.body.classList.toggle('dark', localStorage.getItem('drivepdf-theme') === 'dark');
  document.body.classList.toggle('collapsed', localStorage.getItem('drivepdf-side') === 'closed');
  setSplit(Number(localStorage.getItem('drivepdf-split')) || 43);

  try {
    await refresh();
    const view = location.hash.slice(1);
    state.view = view in VIEW_TITLES && view !== 'work' ? view : 'home';
  } catch (err) {
    if (err.status !== 401) throw err;
    state.user = null;
  }
  render();
}

boot().catch((err) => {
  qs('#main').innerHTML = `<div class="wrap"><h1>Unable to load workspace</h1><p>${escapeHtml(err.message)}</p><p><a href="/">Try again</a></p></div>`;
});
