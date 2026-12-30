'use strict';

// Bumped on every screen change; a refresh that waited on home() while the
// screen changed must not draw over it.
let screenGeneration = 0;

function show(screen, data) {
  screenGeneration += 1;
  const template = document.querySelector(`template[data-screen="${screen}"]`);
  if (!template) throw new Error(`no template for ${screen}`);
  const root = document.getElementById('screen');
  clearBusy();
  if (!KEEPS_STASH.has(screen)) stash = null;
  root.replaceChildren(template.content.cloneNode(true));
  root.dataset.screen = screen;
  fill(root, data || {});
  wire(root);
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

// Every [data-field] gets its key as textContent, never markup: versions and
// error text are data, some of it from a subprocess.
function fill(root, data) {
  root.querySelectorAll('[data-field]').forEach((node) => {
    const value = data[node.dataset.field];
    if (value !== undefined && value !== null) node.textContent = String(value);
  });
  // A section that only makes sense when its field has a value -- the runtime
  // version is empty on every machine where the runtime never installed, and
  // its separator would otherwise render as a trailing " · ".
  root.querySelectorAll('[data-when]').forEach((node) => {
    node.hidden = !data[node.dataset.when];
  });
}

// A tray route lands while a job's screen (install, update) may be
// showing; its nodes are parked, not discarded, so the job's live handlers
// keep a DOM to update and Cancel/Back can put it back.
let stash = null;
// The screens a tray route shows over the parked one; any other show()
// means the parked screen is stale.
const KEEPS_STASH = new Set(['settings', 'quit-confirm', 'quitting']);

function stashScreen() {
  const root = document.getElementById('screen');
  const screen = root.dataset.screen;
  if (!screen || stash || screen === 'settings' || screen === 'quit-confirm') return;
  screenGeneration += 1;
  const nodes = document.createDocumentFragment();
  nodes.append(...root.childNodes);
  stash = { nodes, screen };
}

function restoreScreen() {
  if (!stash) return false;
  const root = document.getElementById('screen');
  clearBusy();
  root.replaceChildren(stash.nodes);
  root.dataset.screen = stash.screen;
  // Parking the screen stopped its timers.
  if (stash.screen === 'account' || stash.screen === 'account:waiting') watchForSignIn();
  stash = null;
  return true;
}

// Runs `tick` every `ms` until the screen drawn just before this call changes.
function whileShowing(ms, tick) {
  const generation = screenGeneration;
  const timer = setInterval(() => {
    if (generation !== screenGeneration) return clearInterval(timer);
    tick();
  }, ms);
}

// setTimeout, so each look waits for the last answer and the bridge sets the
// delay. Parked under Settings it pauses instead of ending.
function pollWhileShowing(firstDelay, tick) {
  const node = document.getElementById('screen').firstElementChild;
  const next = (ms) => setTimeout(async () => {
    if (!node.isConnected) {
      if (stash && stash.nodes.contains(node)) next(ms);
      return;
    }
    let delay = ms;
    try {
      delay = await tick(node);
    } catch (error) {
      delay = ms;
    }
    if (delay !== null) next(delay);
  }, ms);
  next(firstDelay);
}
