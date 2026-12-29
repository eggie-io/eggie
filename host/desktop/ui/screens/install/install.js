'use strict';

// Rows the install screen fills from start_install()'s row list, keyed by
// step name so a pushed 'step' event can find its <li> again. Rebuilt only
// when a fresh install starts, never on a screen swap.
let rowsByName = {};

ACTIONS['start-install'] = async (node, data) => {
  reportPlace('computer');
  const started = await api().start_install();
  // `eggie setup --headless` is already at it: Home shows that.
  if (started.busy) return refresh();
  rowsByName = {};
  show('install:running', Object.assign({ counter: '' }, data));
  const list = document.querySelector('[data-rows]');
  started.rows.forEach((row) => {
    const li = document.createElement('li');
    li.className = 'row-step';
    li.dataset.status = 'waiting';
    li.dataset.name = row.name;
    const progress = el('div', 'row-progress');
    progress.hidden = true;
    const track = el('span', 'track');
    track.append(el('span', 'fill'));
    progress.append(track, el('span', 'pct'));
    li.append(el('span', 'mark'), el('span', 'label', row.label), el('span', 'state', 'Waiting'),
      progress);
    list.appendChild(li);
    rowsByName[row.name] = li;
  });
  // "Step N of M" comes from the list the factory returned, never a literal:
  // seven on Lima, nine on WSL2.
  window.eggie.total = started.rows.length;
  window.eggie.done = 0;
};

// The page names only the code; the app picks the URL.
let deadEndCode = '';
ACTIONS['open-help'] = () => api().open_help(deadEndCode);
ACTIONS['reboot-now'] = () => api().reboot_now();
ACTIONS['open-vm-sign-in-page'] = () => api().open_vm_sign_in_page();

const STATE_WORDS = {
  running: 'Working…', done: 'Done', skipped: 'Done',
  failed: "Didn't work", reboot: 'Needs restart',
};

window.eggie.handlers.install = (event) => {
  if (event.type === 'step') {
    const li = rowsByName[event.step];
    if (li) {
      li.dataset.status = event.status;
      li.querySelector('.state').textContent = (event.status === 'running' && event.message)
        || STATE_WORDS[event.status] || '';
      li.querySelector('.row-reopen')?.remove();
      if (event.status === 'running' && event.reopen) {
        const reopen = el('button', 'btn-ghost btn-sm row-reopen', 'Open the page again');
        reopen.dataset.action = 'open-vm-sign-in-page';
        li.append(reopen);
        wire(li);
      }
    }
    // The overall bar and "Step N of M" move together, on completed steps
    // only -- not on every 'running' tick, and clamped so the last step's
    // 'done' can never read "Step 8 of 7" before the terminal 'done' event
    // (which follows immediately) swaps the screen away.
    if (event.status === 'done' || event.status === 'skipped') {
      window.eggie.done += 1;
      const counter = document.querySelector('[data-field="counter"]');
      if (counter) {
        const step = Math.min(window.eggie.done + 1, window.eggie.total);
        counter.textContent = `Step ${step} of ${window.eggie.total}`;
      }
      const bar = document.querySelector('[data-field="progress"]');
      if (bar) {
        bar.style.width = `${Math.round((window.eggie.done / window.eggie.total) * 100)}%`;
      }
    }
    // fraction is non-null only on the download step: it fills that row's own
    // bar, never the overall bar, or the bar would sit full through the
    // several minutes create_vm/bootstrap/connect/verify/finish still take.
    const download = li && li.querySelector('.row-progress');
    if (download) {
      if (typeof event.fraction === 'number') {
        const pct = `${Math.round(event.fraction * 100)}%`;
        download.querySelector('.fill').style.width = pct;
        download.querySelector('.pct').textContent = pct;
        download.hidden = false;
      } else {
        download.hidden = true;
      }
    }
    return;
  }
  if (event.type === 'done') return showPicker('local');
  if (event.type === 'reboot') return swap('install:reboot');
  if (event.type === 'dead_end') {
    deadEndCode = event.code;
    swap('install:dead-end', event);
    const others = document.querySelector('[data-others]');
    event.others.forEach((title) => others.append(el('li', '', title)));
    others.hidden = !event.others.length;
    return;
  }
  // A worker exception ('crashed', from jobs.py) is otherwise unhandled and
  // would leave the screen spinning forever with no way out but quitting.
  if (event.type === 'failed' || event.type === 'crashed') {
    swap('install:failed', { action: event.action || event.message, message: event.message });
    // The cause is at the end of the guest's output, after pages of pulls.
    const log = document.querySelector('.install-failed details.log');
    log?.addEventListener('toggle', () => {
      const pre = log.querySelector('pre');
      pre.scrollTop = pre.scrollHeight;
    });
    return;
  }
};

// Swap the header without rebuilding the row panel, so the rows keep the
// states the stream already put on them. rowsByName is rebuilt from the
// spliced-in clone (keyed by the data-name each <li> carries) rather than
// left pointing at the pre-clone elements, so a later 'step' event still
// finds its row instead of silently no-oping. The counter and overall bar
// only move on completed steps, so they are carried over too.
function swap(screen, data) {
  const rows = document.querySelector('[data-rows]');
  const keep = rows ? rows.cloneNode(true) : null;
  const counter = document.querySelector('[data-field="counter"]');
  const bar = document.querySelector('[data-field="progress"]');
  const counterText = counter ? counter.textContent : '';
  const barWidth = bar ? bar.style.width : '';
  show(screen, data);
  if (keep) {
    document.querySelector('[data-rows]').replaceWith(keep);
    wire(keep);
    rowsByName = {};
    keep.querySelectorAll('.row-step').forEach((li) => {
      rowsByName[li.dataset.name] = li;
    });
  }
  const newCounter = document.querySelector('[data-field="counter"]');
  if (newCounter) newCounter.textContent = counterText;
  const newBar = document.querySelector('[data-field="progress"]');
  if (newBar) newBar.style.width = barWidth;
}

ACTIONS['start-over'] = async () => { await api().reset_install(); refresh(); };
