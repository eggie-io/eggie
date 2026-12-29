'use strict';

// The agent whose guide is showing, its kitchen and the guide's steps.
let ready = null;

const COUNTS = ['', 'One step', 'Two steps', 'Three steps', 'Four steps', 'Five steps', 'Six steps'];

function showReady(agent, kitchen, steps) {
  connecting = null;
  ready = { agent, kitchen, steps };
  show('connect:ready', {
    agent: agent.name, kitchen: kitchen.title, count: COUNTS[steps.length] || `${steps.length} steps`,
    has_app: agent.has_app, missing: !agent.has_app && agent.state === 'missing',
  });
  const list = document.querySelector('[data-ready-steps]');
  steps.forEach((step, i) => {
    const item = el('li', 'ready-step');
    const pick = el('button', 'ready-pick');
    pick.type = 'button';
    pick.append(el('span', 'ready-num', String(i + 1)));
    const text = el('span', 'ready-text');
    text.append(el('span', 'ready-title', step.title), stepBody(step.body));
    pick.append(text);
    pick.addEventListener('click', () => pickStep(i));
    item.append(pick);
    list.append(item);
  });
  const viewer = document.querySelector('[data-viewer]');
  // The dialog itself is the backdrop; the stage is the empty space around the picture.
  // A press that began on the picture, or the second click of the double-click
  // that opened the viewer, must not close it.
  let pressed = null;
  viewer.addEventListener('pointerdown', (event) => { pressed = event.target; });
  viewer.addEventListener('click', (event) => {
    const outside = event.target === viewer || event.target === viewer.firstElementChild;
    if (outside && pressed === event.target && event.detail < 2) viewer.close();
  });
  const first = steps.findIndex((step) => step.media.length);
  pickStep(first < 0 ? 0 : first);
}

function pickStep(index) {
  const step = ready.steps[index];
  document.querySelectorAll('.ready-step').forEach((item, i) => {
    item.classList.toggle('picked', i === index);
    item.querySelector('button').setAttribute('aria-pressed', String(i === index));
  });
  const pane = document.querySelector('[data-ready-media]');
  const pictures = (step ? step.media : []).map(mediaPath).filter(Boolean);
  pane.replaceChildren(...pictures.map((path) => {
    const img = el('img');
    img.src = path;
    img.alt = step.alt;
    const zoom = el('button', 'ready-zoom');
    zoom.type = 'button';
    zoom.title = 'Enlarge';
    const badge = el('span', 'zoom-badge');
    badge.append(el('span', 'ic ic-maximize'));
    zoom.append(img, badge);
    zoom.addEventListener('click', () => openViewer(path, step.alt));
    return zoom;
  }));
  if (!pictures.length) pane.append(el('p', 'ready-placeholder', step ? step.alt : ''));
}

// A guide body is HTML from a checked manifest. It is rebuilt from the
// allowlisted tags only, as new elements: never parsed into the page itself.
const BODY_TAGS = new Set(['P', 'UL', 'OL', 'LI', 'STRONG', 'EM', 'B', 'I', 'CODE', 'KBD', 'BR']);

function stepBody(html) {
  const parsed = new DOMParser().parseFromString(String(html || ''), 'text/html');
  const copy = (from, to) => {
    from.childNodes.forEach((node) => {
      if (node.nodeType === Node.TEXT_NODE) {
        to.append(document.createTextNode(node.textContent));
      } else if (node.nodeType === Node.ELEMENT_NODE) {
        if (!BODY_TAGS.has(node.tagName)) return copy(node, to);
        const built = document.createElement(node.tagName.toLowerCase());
        copy(node, built);
        to.append(built);
      }
    });
  };
  const body = el('div', 'step-body');
  copy(parsed.body, body);
  return body;
}

ACTIONS['open-agent'] = () => api().open_agent(ready.agent.id, ready.kitchen.id);
ACTIONS['connect-done'] = async () => {
  await api().mark_done(ready.agent.id, ready.kitchen.id);
  return refresh();
};
