/* Logo Dedupe Reviewer — client.
 *
 * One set on screen at a time. Every keystroke either records a decision or
 * moves you along; nothing is written to disk from here. Decisions go to the
 * reviewer database and are applied later by apply.py.
 */

const state = {
  queue: 'A',
  sets: [],
  cursor: 0,
  lastId: 0,
  exhausted: false,
  loading: false,
  focusedRow: 0,
  undo: [],
  folders: [],
  summary: null,
  renameTarget: null,
  moveTarget: null,
};

const $ = (id) => document.getElementById(id);
const stage = $('stage');

// ---------------------------------------------------------------- utilities

function esc(value) {
  return String(value ?? '').replace(/[&<>"']/g, (ch) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]
  ));
}

function bytes(n) {
  if (!n) return '0 B';
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(0)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { 'Content-Type': 'application/json' },
    ...options,
  });
  if (!response.ok) {
    let detail = response.statusText;
    try { detail = (await response.json()).detail ?? detail; } catch { /* keep status */ }
    throw new Error(detail);
  }
  return response.status === 204 ? null : response.json();
}

let toastTimer = null;
function toast(message, isError = false) {
  const el = $('toast');
  el.textContent = message;
  el.classList.toggle('err', isError);
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.hidden = true; }, isError ? 4200 : 1900);
}

const modalOpen = () => [...document.querySelectorAll('.modal-backdrop')].some((m) => !m.hidden);

// ---------------------------------------------------------------- summary

async function refreshSummary() {
  state.summary = await api('/api/summary');
  const { queues, pending_deletes, pending_bytes, library_root } = state.summary;

  $('queues').innerHTML = queues.map((q) => `
    <button class="queue-tab ${q.queue === state.queue ? 'active' : ''}" data-queue="${q.queue}">
      <span class="tab-letter">${q.queue}</span>
      <span>${esc(q.label)}</span>
      <span class="tab-count">${q.pending.toLocaleString()} / ${q.total.toLocaleString()}</span>
    </button>
  `).join('');

  document.querySelectorAll('.queue-tab').forEach((tab) => {
    tab.onclick = () => switchQueue(tab.dataset.queue);
  });

  $('stat-deletes').textContent = pending_deletes.toLocaleString();
  $('stat-bytes').textContent = bytes(pending_bytes);
  $('library-root').textContent = library_root;
}

// ---------------------------------------------------------------- loading

async function loadMore() {
  if (state.loading || state.exhausted) return;
  state.loading = true;
  try {
    const data = await api(`/api/sets?queue=${state.queue}&status=pending&limit=12&after_id=${state.lastId}`);
    if (!data.sets.length) {
      state.exhausted = true;
    } else {
      state.sets.push(...data.sets);
      state.lastId = data.sets[data.sets.length - 1].id;
    }
  } catch (err) {
    toast(err.message, true);
  } finally {
    state.loading = false;
  }
}

async function switchQueue(queue) {
  state.queue = queue;
  state.sets = [];
  state.cursor = 0;
  state.lastId = 0;
  state.exhausted = false;
  state.focusedRow = 0;
  await refreshSummary();
  await loadMore();
  render();
}

function current() {
  return state.sets[state.cursor] ?? null;
}

async function next() {
  state.focusedRow = 0;
  if (state.cursor < state.sets.length - 1) {
    state.cursor += 1;
  } else {
    await loadMore();
    if (state.cursor < state.sets.length - 1) state.cursor += 1;
  }
  // Keep a buffer ahead so J never stalls on a network round trip.
  if (state.sets.length - state.cursor < 4) loadMore();
  render();
}

function prev() {
  state.focusedRow = 0;
  if (state.cursor > 0) state.cursor -= 1;
  render();
}

// ---------------------------------------------------------------- decisions

async function decide(fileId, action, payload = null) {
  const set = current();
  const member = set?.members.find((m) => m.id === fileId);
  const rollback = {
    fileId,
    previous: member?.decision ?? 'keep',
    previousPayload: member?.decision_payload ?? null,
  };

  try {
    await api('/api/decisions', {
      method: 'POST',
      body: JSON.stringify({ file_id: fileId, action, payload, set_id: set?.id ?? null }),
    });
    // Only offer an undo for a change that actually landed.
    state.undo.push(rollback);
    if (member) {
      member.decision = action === 'keep' ? null : action;
      member.decision_payload = payload;
    }
    render();
    refreshSummary();
  } catch (err) {
    toast(err.message, true);
  }
}

async function undo() {
  const last = state.undo.pop();
  if (!last) return toast('Nothing to undo');
  try {
    await api('/api/decisions', {
      method: 'POST',
      body: JSON.stringify({
        file_id: last.fileId,
        action: last.previous ?? 'keep',
        payload: last.previousPayload,
        set_id: current()?.id ?? null,
      }),
    });
    const member = current()?.members.find((m) => m.id === last.fileId);
    if (member) {
      member.decision = last.previous === 'keep' ? null : last.previous;
      member.decision_payload = last.previousPayload;
    }
    toast('Undone');
    render();
    refreshSummary();
  } catch (err) {
    toast(err.message, true);
  }
}

/* Queue the spec-compliant rename without opening the modal.
 * Files with no colours in the name get them sampled from the artwork first —
 * that is one disk read, so it happens here on click rather than on render. */
async function takeSuggestion(fileId) {
  const member = current()?.members.find((m) => m.id === fileId);
  if (!member?.can_suggest) return;

  let newName = member.suggested_name ?? member.stem;
  if (member.needs_colors) {
    try {
      const result = await api(`/api/files/${fileId}/suggest?colors=true`);
      if (result.suggestion) newName = result.suggestion;
    } catch (err) {
      toast(`Colour sampling failed, using name only: ${err.message}`, true);
    }
  }

  if (newName === member.stem) return toast('Name already clean');
  await decide(fileId, 'rename', newName);
  toast(`Rename queued: ${newName}`);
}

function toggleDelete(index) {
  const set = current();
  if (!set || !set.members[index]) return;
  const member = set.members[index];
  state.focusedRow = index;
  decide(member.id, member.decision === 'delete' ? 'keep' : 'delete');
}

async function acceptDefaults() {
  const set = current();
  if (!set) return;
  try {
    const result = await api(`/api/sets/${set.id}/accept`, { method: 'POST' });
    set.status = 'done';
    toast(result.deletes ? `Accepted — ${result.deletes} queued for deletion` : 'Accepted — keeping all');
    refreshSummary();
    await next();
  } catch (err) {
    toast(err.message, true);
  }
}

async function markReviewed() {
  const set = current();
  if (!set) return;
  try {
    await api(`/api/sets/${set.id}/status`, { method: 'POST', body: JSON.stringify({ status: 'done' }) });
    set.status = 'done';
    refreshSummary();
    await next();
  } catch (err) {
    toast(err.message, true);
  }
}

// ---------------------------------------------------------------- rendering

function memberPills(member, showDistance) {
  const pills = [];
  pills.push(`<span class="pill tag">${esc(member.folder_tag)}</span>`);
  if (member.width) pills.push(`<span class="pill">${member.width}&times;${member.height}</span>`);
  pills.push(`<span class="pill">${bytes(member.size)}</span>`);
  if (member.has_alpha) pills.push('<span class="pill alpha">transparent</span>');
  if (showDistance) {
    pills.push(member.distance === 0
      ? '<span class="pill ok">reference</span>'
      : `<span class="pill">${member.distance} bits differ</span>`);
  }
  const naming = member.naming ?? { category: '', issues: [] };
  if (naming.category === 'main') pills.push('<span class="pill ok">spec name</span>');
  else if (naming.category === 'missing colors') pills.push('<span class="pill issue">no colours</span>');
  naming.issues.slice(0, 3).forEach((issue) => {
    pills.push(`<span class="pill issue">${esc(issue)}</span>`);
  });
  if (member.other_tags?.length) {
    pills.push(`<span class="pill">+${member.other_tags.length} more tag${member.other_tags.length > 1 ? 's' : ''}</span>`);
  }
  return pills.join('');
}

function decisionNote(member) {
  if (member.decision === 'rename') return `<div class="queued-note">rename &rarr; ${esc(member.decision_payload)}</div>`;
  if (member.decision === 'move') return `<div class="queued-note">move &rarr; ${esc(member.decision_payload)}</div>`;
  if (member.decision === 'delete') return '<div class="queued-note">queued for deletion</div>';
  return '';
}

/* Preview of what "Take suggestion" would do, so the name is visible before
   you commit to it. Colours are appended on click, not here — sampling them
   means reading the artwork off disk. */
function suggestionHint(member) {
  if (member.decision || !member.can_suggest) return '';
  const stem = member.suggested_name ?? member.stem;
  return `<div class="suggest-hint">
      suggest &rarr; <span class="suggest-name">${esc(stem)}${member.needs_colors ? '_&hellip;' : ''}${esc(member.ext)}</span>
      ${member.needs_colors ? '<span class="pill">+ colours sampled from art</span>' : ''}
    </div>`;
}

function takeButton(member) {
  if (member.can_suggest) {
    return `<button class="btn small take" data-act="take" data-id="${member.id}"
      title="Rename to the spec-compliant suggestion">Take suggestion</button>`;
  }
  return `<button class="btn small take" disabled
    title="This filename already matches the spec">Name already clean</button>`;
}

function rowActions(member) {
  const isDelete = member.decision === 'delete';
  return `
    <div class="row-actions">
      <button class="btn small ${isDelete ? '' : 'danger'}" data-act="toggle" data-id="${member.id}">
        ${isDelete ? 'Keep' : 'Delete'}
      </button>
      <button class="btn small" data-act="rename" data-id="${member.id}">Rename</button>
      <button class="btn small" data-act="move" data-id="${member.id}">Move</button>
      <button class="btn small ghost" data-act="open" data-id="${member.id}" title="Open full size">&#8599;</button>
      ${takeButton(member)}
    </div>`;
}

function renderExact(set) {
  const tags = set.folder_tags.map((t) => `<span class="badge tag">${esc(t)}</span>`).join(' ');
  const crossFolder = set.queue === 'B';

  return `
  <div class="card">
    <div class="card-head">
      <span class="card-title">${set.members.length} identical copies</span>
      <span class="badge">${esc(set.queue_label)}</span>
      ${tags}
      ${set.status === 'done' ? '<span class="badge done">reviewed</span>' : ''}
      <span class="spacer"></span>
      <span class="foot-note">${bytes(set.reclaimable)} reclaimable if accepted</span>
    </div>

    <div class="exact-body">
      <div class="hero">
        <div class="thumb-frame">
          <img src="/thumb/${set.key}" alt="" loading="eager">
        </div>
        <p class="hero-note">
          Every copy is byte-identical, so one preview shows them all.<br>
          ${crossFolder
            ? 'These sit under different tags — keeping each filing is usually correct.'
            : 'All copies share one folder, so the extras add no filing information.'}
        </p>
      </div>

      <div class="rows">
        ${set.members.map((member, index) => `
          <div class="row ${index === state.focusedRow ? 'focused' : ''} ${member.decision ? `marked-${member.decision}` : ''}">
            <div class="row-index">${index + 1}</div>
            <div class="row-main">
              <div class="row-name ${member.decision === 'delete' ? 'struck' : ''}">${esc(member.filename)}</div>
              <div class="row-meta">${memberPills(member, false)}</div>
              ${suggestionHint(member)}
              ${decisionNote(member)}
            </div>
            ${rowActions(member)}
          </div>
        `).join('')}
      </div>
    </div>

    ${cardFoot(set)}
  </div>`;
}

function renderNear(set) {
  return `
  <div class="card">
    <div class="card-head">
      <span class="card-title">${set.members.length} similar images</span>
      <span class="badge">${esc(set.queue_label)}</span>
      <span class="badge warn">not identical &mdash; compare before deleting</span>
      ${set.status === 'done' ? '<span class="badge done">reviewed</span>' : ''}
      <span class="spacer"></span>
      <span class="foot-note">nothing preselected</span>
    </div>

    <div class="near-grid">
      ${set.members.map((member, index) => `
        <div class="tile ${index === state.focusedRow ? 'focused' : ''} ${member.decision ? `marked-${member.decision}` : ''}">
          <div class="thumb-frame small">
            <img src="/thumb/${member.md5}" alt="" loading="lazy">
          </div>
          <div class="tile-body">
            <div class="tile-name ${member.decision === 'delete' ? 'struck' : ''}">
              <span class="pill">${index + 1}</span> ${esc(member.filename)}
            </div>
            <div class="tile-meta">${memberPills(member, true)}</div>
            ${suggestionHint(member)}
            ${decisionNote(member)}
            <div class="tile-actions">
              <button class="btn small ${member.decision === 'delete' ? '' : 'danger'}" data-act="toggle" data-id="${member.id}">
                ${member.decision === 'delete' ? 'Keep' : 'Delete'}
              </button>
              <button class="btn small" data-act="rename" data-id="${member.id}">Rename</button>
              <button class="btn small ghost" data-act="open" data-id="${member.id}">&#8599;</button>
            </div>
            <div class="tile-actions">${takeButton(member)}</div>
          </div>
        </div>
      `).join('')}
    </div>

    ${cardFoot(set)}
  </div>`;
}

function cardFoot(set) {
  const queued = set.members.filter((m) => m.decision === 'delete').length;
  // Every copy in an exact set is the same logo, so one name should cover them
  // all. Near-duplicates are different images and are excluded.
  const groupRename = set.kind === 'exact'
    ? `<button class="btn take" data-act="group-rename">Rename whole group <kbd>G</kbd></button>`
    : '';
  return `
    <div class="card-foot">
      <button class="btn primary" data-act="accept">Accept suggestion <kbd>A</kbd></button>
      <button class="btn" data-act="reviewed">Mark reviewed <kbd>Enter</kbd></button>
      ${groupRename}
      <span class="spacer"></span>
      <span class="foot-note">${queued} of ${set.members.length} queued for deletion</span>
      <button class="btn ghost" data-act="prev">&larr; <kbd>K</kbd></button>
      <button class="btn ghost" data-act="next"><kbd>J</kbd> &rarr;</button>
    </div>`;
}

function render() {
  const set = current();

  if (!set) {
    stage.innerHTML = state.loading
      ? '<div class="empty">Loading…</div>'
      : `<div class="empty">
           <div>
             <strong>Queue ${state.queue} is clear</strong>
             Nothing left to review here. Try another queue, or apply your decisions:<br>
             <code>python -m scripts.logo_review.apply</code>
           </div>
         </div>`;
    $('position').textContent = '—';
    return;
  }

  stage.innerHTML = set.kind === 'exact' ? renderExact(set) : renderNear(set);
  stage.scrollTop = 0;

  const total = state.summary?.queues.find((q) => q.queue === state.queue)?.pending ?? 0;
  $('position').textContent = `Queue ${state.queue} — set ${state.cursor + 1} of ${total.toLocaleString()} pending (id ${set.id})`;

  stage.querySelectorAll('[data-act]').forEach((button) => {
    const id = Number(button.dataset.id);
    const actions = {
      toggle: () => toggleDelete(set.members.findIndex((m) => m.id === id)),
      rename: () => openRename(id),
      take: () => takeSuggestion(id),
      move: () => openMove(id),
      open: () => window.open(`/full/${id}`, '_blank'),
      accept: acceptDefaults,
      reviewed: markReviewed,
      'group-rename': () => openGroupRename(set.id),
      next,
      prev,
    };
    button.onclick = actions[button.dataset.act];
  });
}

// ---------------------------------------------------------------- rename

/* Rename every copy in an exact set to one name. The copies are identical
 * bytes filed under different tags, so they are the same logo and should not
 * carry three different filenames. */
async function openGroupRename(setId) {
  const set = current();
  if (!set || set.id !== setId || set.kind !== 'exact') return;

  state.renameTarget = null;
  state.renameGroup = set;

  $('rename-title').textContent = `Rename all ${set.members.length} copies`;
  $('rename-path').textContent = `${set.folder_tags.length} tag folder${set.folder_tags.length > 1 ? 's' : ''}: ${set.folder_tags.join(', ')}`;
  $('rename-ext').textContent = set.members[0].ext;
  $('rename-input').value = set.members[0].stem;
  $('rename-swatches').innerHTML = '';
  $('rename-compliance').innerHTML = '<span class="muted">Loading suggestion…</span>';

  $('rename-targets').hidden = false;
  $('rename-targets').innerHTML = set.members
    .map((m) => `<div class="target-line"><span class="pill tag">${esc(m.folder_tag)}</span> ${esc(m.filename)}</div>`)
    .join('');

  $('rename-modal').hidden = false;
  $('rename-input').focus();
  $('rename-input').select();

  try {
    const suggestion = await api(`/api/sets/${setId}/suggest`);
    state.renameSuggestion = suggestion;
    $('rename-input').value = suggestion.suggestion;
    renderCompliance(suggestion);
    if (suggestion.sampled_colors?.length) {
      $('rename-swatches').innerHTML = suggestion.sampled_colors
        .map((hex) => `<span class="swatch" style="background:#${hex}" title="#${hex}"></span>`)
        .join('');
    }
    const notes = [`based on ${esc(suggestion.based_on)}`];
    if (suggestion.collisions) {
      notes.push(`${suggestion.collisions} copy in the same folder will get a numeric suffix`);
    }
    $('rename-compliance').insertAdjacentHTML(
      'beforeend',
      `<div class="suggest-hint">${notes.join(' &middot; ')}</div>`,
    );
  } catch (err) {
    $('rename-compliance').innerHTML = `<span class="muted">${esc(err.message)}</span>`;
  }
}

async function openRename(fileId) {
  const member = current()?.members.find((m) => m.id === fileId);
  if (!member) return;
  state.renameTarget = member;
  state.renameGroup = null;

  $('rename-title').textContent = 'Rename file';
  $('rename-targets').hidden = true;
  $('rename-path').textContent = member.path;
  $('rename-ext').textContent = member.ext;
  $('rename-input').value = member.decision === 'rename' ? member.decision_payload : member.stem;
  $('rename-swatches').innerHTML = '';
  $('rename-compliance').innerHTML = '<span class="muted">Loading suggestion…</span>';
  $('rename-modal').hidden = false;
  $('rename-input').focus();
  $('rename-input').select();

  try {
    // Colours are read off the artwork, which needs a disk read — ask for the
    // name suggestion first so the box is usable immediately.
    const suggestion = await api(`/api/files/${fileId}/suggest?colors=true`);
    state.renameSuggestion = suggestion;
    renderCompliance(suggestion);
    if (suggestion.sampled_colors?.length) {
      $('rename-swatches').innerHTML = suggestion.sampled_colors
        .map((hex) => `<span class="swatch" style="background:#${hex}" title="#${hex}"></span>`)
        .join('');
    }
  } catch (err) {
    $('rename-compliance').innerHTML = `<span class="muted">${esc(err.message)}</span>`;
  }
}

function renderCompliance(suggestion) {
  const line = (label, report) => {
    const pills = report.issues.length
      ? report.issues.map((i) => `<span class="pill issue">${esc(i)}</span>`).join('')
      : '<span class="pill ok">clean</span>';
    return `<div class="compliance-line">
        <span class="label">${label}</span>
        <span class="pill ${report.category === 'main' ? 'ok' : ''}">${esc(report.category)}</span>
        ${pills}
      </div>`;
  };
  $('rename-compliance').innerHTML =
    line('now', suggestion.before) + line('after', suggestion.after);
}

function closeRename() {
  $('rename-modal').hidden = true;
  state.renameTarget = null;
  state.renameGroup = null;
}

$('btn-suggest').onclick = () => {
  if (state.renameSuggestion) $('rename-input').value = state.renameSuggestion.suggestion;
};

$('btn-colors').onclick = async () => {
  const target = state.renameTarget;
  const group = state.renameGroup;
  if (!target && !group) return;
  try {
    const result = group
      ? await api(`/api/sets/${group.id}/suggest`)
      : await api(`/api/files/${target.id}/suggest?colors=true`);
    if (!result.sampled_colors?.length) return toast('No colours could be sampled');
    const base = $('rename-input').value.replace(/(_[0-9a-fA-F]{6})+$/, '');
    $('rename-input').value = `${base}_${result.sampled_colors.join('_')}`;
    $('rename-swatches').innerHTML = result.sampled_colors
      .map((hex) => `<span class="swatch" style="background:#${hex}" title="#${hex}"></span>`)
      .join('');
  } catch (err) {
    toast(err.message, true);
  }
};

$('rename-save').onclick = async () => {
  const value = $('rename-input').value.trim();
  if (!value) return;

  if (state.renameGroup) {
    const members = state.renameGroup.members;
    let queued = 0;
    for (const member of members) {
      if (member.stem === value) continue;   // already correct, leave it alone
      await decide(member.id, 'rename', value);
      queued += 1;
    }
    closeRename();
    return toast(queued
      ? `Rename queued for ${queued} of ${members.length} copies`
      : 'All copies already use that name');
  }

  const target = state.renameTarget;
  if (!target) return;
  if (value === target.stem) { closeRename(); return toast('Name unchanged'); }
  await decide(target.id, 'rename', value);
  closeRename();
  toast('Rename queued');
};

$('rename-cancel').onclick = closeRename;

// ---------------------------------------------------------------- move

async function openMove(fileId) {
  const member = current()?.members.find((m) => m.id === fileId);
  if (!member) return;
  state.moveTarget = member;
  $('move-path').textContent = member.path;
  $('move-filter').value = '';
  $('move-modal').hidden = false;

  try {
    if (!state.folders.length) {
      state.folders = (await api('/api/folders')).folders;
    }
    renderFolderOptions('');
    $('move-filter').focus();
  } catch (err) {
    toast(err.message, true);
  }
}

function renderFolderOptions(filter) {
  const needle = filter.toLowerCase();
  const sourceTag = state.moveTarget?.folder_tag;
  $('move-select').innerHTML = state.folders
    .filter((f) => f.tag.toLowerCase().includes(needle) && f.tag !== sourceTag)
    .map((f) => `<option value="${esc(f.tag)}">${esc(f.tag)} — ${f.files.toLocaleString()} files</option>`)
    .join('');
}

$('move-filter').oninput = (event) => renderFolderOptions(event.target.value);
$('move-cancel').onclick = () => { $('move-modal').hidden = true; state.moveTarget = null; };
$('move-save').onclick = async () => {
  const destination = $('move-select').value;
  if (!destination || !state.moveTarget) return toast('Pick a destination folder');
  await decide(state.moveTarget.id, 'move', destination);
  $('move-modal').hidden = true;
  state.moveTarget = null;
  toast('Move queued');
};

// ---------------------------------------------------------------- help

$('btn-help').onclick = () => { $('help-modal').hidden = false; };
$('help-close').onclick = () => { $('help-modal').hidden = true; };

// ---------------------------------------------------------------- keyboard

document.addEventListener('keydown', (event) => {
  if (event.target.matches('input, select, textarea')) {
    if (event.key === 'Escape') {
      closeRename();
      $('move-modal').hidden = true;
    }
    if (event.key === 'Enter' && event.target.id === 'rename-input') $('rename-save').click();
    if (event.key === 'Enter' && event.target.id === 'move-filter') $('move-save').click();
    return;
  }

  if (event.key === 'Escape') {
    document.querySelectorAll('.modal-backdrop').forEach((m) => { m.hidden = true; });
    return;
  }
  if (modalOpen()) return;

  const set = current();
  const focused = set?.members[state.focusedRow];

  if (event.key >= '1' && event.key <= '9') {
    toggleDelete(Number(event.key) - 1);
    return;
  }

  switch (event.key.toLowerCase()) {
    case 'j': next(); break;
    case 'k': prev(); break;
    case 'a': acceptDefaults(); break;
    case 'enter': markReviewed(); break;
    case 'r': if (focused) openRename(focused.id); break;
    case 't': if (focused) takeSuggestion(focused.id); break;
    case 'g': if (set?.kind === 'exact') openGroupRename(set.id); break;
    case 'm': if (focused) openMove(focused.id); break;
    case 'u': undo(); break;
    case 'f': if (focused) window.open(`/full/${focused.id}`, '_blank'); break;
    case 'arrowdown':
      if (set) { state.focusedRow = Math.min(state.focusedRow + 1, set.members.length - 1); render(); }
      break;
    case 'arrowup':
      if (set) { state.focusedRow = Math.max(state.focusedRow - 1, 0); render(); }
      break;
    case '?': $('help-modal').hidden = false; break;
    default: return;
  }
  event.preventDefault();
});

// ---------------------------------------------------------------- boot

(async function start() {
  try {
    await refreshSummary();
    await loadMore();
    render();
  } catch (err) {
    stage.innerHTML = `<div class="empty"><div><strong>Could not load the queue</strong>${esc(err.message)}</div></div>`;
  }
})();
