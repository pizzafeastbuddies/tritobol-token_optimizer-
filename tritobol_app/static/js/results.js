import { api } from './api.js';
import { $, clear, h } from './dom.js';
import { renderDiff } from './diffview.js';
import {
  clipForDisplay, codePointLength, downloadFilename, formatInt, formatPercent, personalDataActive, personalSummary, savingsSummary, sensitiveSummary, truncationSummary,
} from './lib.js';
import { saveLocalPrompt, state } from './store.js';

const TABS = ['compare', 'diff', 'details'];
let shown = null;

function banner(summary) {
  const cls = { warn: 'banner-warn', ok: 'banner-ok', info: 'banner-info', error: 'banner-error' }[summary.level];
  return h('div', { class: `banner ${cls}`, role: summary.level === 'warn' || summary.level === 'error' ? 'alert' : 'status' },
    h('h3', {}, summary.headline), h('ul', {}, summary.details.map((d) => h('li', {}, d))));
}

function tiles(result) {
  const s = result.stats, sv = savingsSummary(s);
  const tile = (label, value, sub, accent) => h('div', { class: `tile${accent ? ' tile-accent' : ''}` },
    h('span', { class: 'label' }, label), h('span', { class: 'value' }, value), sub ? h('span', { class: 'sub' }, sub) : null);
  return [
    tile('Original tokens', formatInt(s.original_tokens), `${formatInt(s.original_chars)} characters`),
    tile('Optimized tokens', formatInt(s.optimized_tokens), `${formatInt(s.optimized_chars)} characters`),
    tile(s.saved_tokens < 0 ? 'Tokens added' : 'Tokens saved', formatInt(Math.abs(s.saved_tokens)), sv.kind === 'increase' ? 'output is longer' : null),
    tile('Reduction', formatPercent(s.saved_percent), s.original_tokens === 0 ? 'empty input' : sv.kind === 'none' ? 'no change in tokens' : null, true),
  ];
}

function pane(title, text, tokens) {
  const wrap = h('section', { class: 'pane' });
  const view = clipForDisplay(text);
  const pre = h('pre', { tabindex: '0', 'aria-label': `${title} text` });
  if (text === '') pre.append(h('span', { class: 'empty-note' }, '(empty)'));
  else pre.append(view.text);
  wrap.append(h('h3', {}, title, h('span', {}, `${formatInt(tokens)} tokens · ${formatInt(codePointLength(text))} chars`)), pre);
  if (view.clipped) {
    const btn = h('button', { type: 'button', class: 'btn btn-small' }, `Showing the first ${formatInt(view.text.length)} of ${formatInt(view.total)} characters — show all`);
    btn.addEventListener('click', () => { pre.textContent = text; btn.remove(); });
    wrap.append(btn);
  }
  return wrap;
}

function details(result) {
  const s = result.stats;
  const root = h('div', { class: 'analytics-grid' });
  const kv = (rows) => h('dl', { class: 'stat-list' }, rows.flatMap(([k, v]) => [h('dt', {}, k), h('dd', {}, v)]));
  root.append(
    h('div', { class: 'card' }, h('h3', {}, 'What the cleanup removed'), kv([
      ['Repeated paragraphs', formatInt(s.removed_paragraphs)], ['Repeated lines', formatInt(s.removed_lines)],
      ['Repeated sentences', formatInt(s.removed_sentences)], ['Separator lines', formatInt(s.removed_separators)],
      ['Characters removed', formatInt(s.removed_chars)], ['Tokens discarded by budget', formatInt(s.discarded_tokens)]])),
    h('div', { class: 'card' }, h('h3', {}, 'Run settings'), kv([
      ['Tokenizer', result.tokenizer.label], ['Token budget', result.budget.requested == null ? 'none' : formatInt(result.budget.requested)],
      ['Strategy', result.options.task_type], ['Credential values', result.options.sensitive_data],
      ['Personal data', personalDataActive(result.options) ? 'replaced with tags' : 'left unchanged'],
      ['Protect code blocks', result.options.protect_code_blocks ? 'yes' : 'no'], ['Engine version', result.engine_version], ['Time', `${formatInt(result.elapsed_ms)} ms`]])));
  if (result.notes.length) root.append(h('div', { class: 'card' }, h('h3', {}, 'Notes'), h('ul', {}, result.notes.map((n) => h('li', {}, n)))));
  const segs = h('div', { class: 'card' }, h('h3', {}, 'Segments'));
  if (result.sensitive_findings) segs.append(h('p', { class: 'hint' }, `${result.sensitive_findings} credential-looking value(s) matched a pattern (values are never shown). Detection is pattern-based and incomplete.`));
  if (result.personal_findings) segs.append(h('p', { class: 'hint' }, `${result.personal_findings} personal data item(s) were found and tagged (values are never shown). Detection is rule-based and incomplete.`));
  segs.append(h('div', { class: 'table-wrap' }, h('table', {},
    h('thead', {}, h('tr', {}, h('th', {}, 'Kind'), h('th', {}, 'Status'), h('th', {}, 'Detail'), h('th', { class: 'num' }, 'Tokens'))),
    h('tbody', {}, result.segments.map((g) => h('tr', {}, h('td', {}, g.kind + (g.provider ? ` (${g.provider})` : '')), h('td', {}, g.status), h('td', {}, g.detail),
      h('td', { class: 'num' }, `${formatInt(g.original_tokens)} → ${formatInt(g.optimized_tokens)}`)))))));
  root.append(segs);
  return root;
}

export function selectTab(name) {
  TABS.forEach((t) => {
    const on = t === name;
    $(`tab-${t}`).setAttribute('aria-selected', String(on));
    $(`tab-${t}`).tabIndex = on ? 0 : -1;
    $(`panel-${t}`).hidden = !on;
  });
}

export function renderResult(result, sourceText, sourceName) {
  shown = { result, sourceText };
  const root = $('results');
  root.hidden = false;
  const banners = clear($('result-banner'));
  banners.append(banner(truncationSummary(result)));
  const sens = sensitiveSummary(result);
  if (sens) banners.append(banner(sens));
  const personal = personalSummary(result);
  if (personal) banners.append(banner(personal));
  clear($('result-tiles')).append(...tiles(result));
  clear($('panel-compare')).append(h('div', { class: 'compare' }, pane('Original', sourceText, result.stats.original_tokens), pane('Optimized', result.text, result.stats.optimized_tokens)));
  renderDiff($('panel-diff'), result.diff);
  clear($('panel-details')).append(details(result));
  $('export-name').value = downloadFilename(sourceName);
  clear($('export-status'));
  selectTab('compare');
}

function status(msg, ok) { const el = $('export-status'); el.textContent = msg; el.className = ok ? 'ok-text' : 'err-text'; }

export function renderResultsPage() {
  const empty = $('results-empty');
  const page = $('results-page');
  if (!empty || !page) return;
  const { result, sourceText, sourceName } = state;
  if (!result || typeof sourceText !== 'string') {
    empty.hidden = false;
    page.hidden = true;
    clear(page);
    return;
  }
  empty.hidden = true;
  page.hidden = false;
  const banners = h('div', {});
  banners.append(banner(truncationSummary(result)));
  const sens = sensitiveSummary(result);
  if (sens) banners.append(banner(sens));
  const personal = personalSummary(result);
  if (personal) banners.append(banner(personal));
  const diff = h('div', {});
  renderDiff(diff, result.diff);
  clear(page).append(
    banners,
    h('div', { class: 'tiles' }, ...tiles(result)),
    h('p', { class: 'fineprint' }, sourceName ? `Source: ${sourceName}` : 'The latest run in this tab.'),
    h('h2', {}, 'Compare'),
    h('div', { class: 'compare' }, pane('Original', sourceText, result.stats.original_tokens), pane('Optimized', result.text, result.stats.optimized_tokens)),
    h('h2', {}, 'Diff'),
    diff,
    h('p', {}, h('a', { class: 'btn', href: '#/optimize' }, 'Back to the optimizer')),
  );
}

export function initResults() {
  TABS.forEach((t, i) => {
    $(`tab-${t}`).addEventListener('click', () => selectTab(t));
    $(`tab-${t}`).addEventListener('keydown', (e) => {
      const next = e.key === 'ArrowRight' ? (i + 1) % TABS.length : e.key === 'ArrowLeft' ? (i + TABS.length - 1) % TABS.length : null;
      if (next !== null) { e.preventDefault(); selectTab(TABS[next]); $(`tab-${TABS[next]}`).focus(); }
    });
  });
  $('btn-download').addEventListener('click', () => {
    if (!shown) return;
    const blob = new Blob([shown.result.text], { type: 'text/plain;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = h('a', { href: url, download: $('export-name').value.trim() || 'optimized.txt' });
    document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    status('Download started. Your browser saves it as a new file; the original is untouched.', true);
  });
  $('btn-save-copy').addEventListener('click', async () => {
    if (!shown) return;
    const btn = $('btn-save-copy'); btn.disabled = true;
    try {
      const { export: saved } = await api.exportText({ text: shown.result.text, filename: $('export-name').value, directory: $('export-dir').value });
      status(`Saved a new file: ${saved.path}${saved.renamed ? ' (the name already existed, so a numbered name was used)' : ''}`, true);
    } catch (err) { status(`Export failed: ${err.message}`, false); } finally { btn.disabled = false; }
  });
  $('btn-copy').addEventListener('click', async () => {
    if (!shown) return;
    try { await navigator.clipboard.writeText(shown.result.text); status('Optimized text copied to the clipboard.', true); }
    catch { status('Copy was blocked by the browser. Use Download instead.', false); }
  });
  $('btn-save-prompt')?.addEventListener('click', () => {
    const note = $('save-prompt-status');
    const say = (message, ok) => { if (!note) return; note.textContent = message; note.className = ok ? 'ok-text' : 'err-text'; };
    if (!$('save-prompt-ack')?.checked) {
      say('Tick the box to confirm that the original and optimized text will be stored in this browser.', false);
      return;
    }
    const saved = saveLocalPrompt();
    say(saved.ok ? 'Prompt saved in this browser. It appears in Prompt history and is not sent anywhere.' : saved.error, saved.ok);
  });
}
export const _state = state;
