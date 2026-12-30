'use strict';

// `payment` is what went to the checkout page: Back from the wait restores it,
// and 1e's "Paid" line reads it.
let kitchenForm = null;
let payment = null;

async function newKitchen(draft) {
  const generation = screenGeneration;
  const catalog = await api().catalog();
  if (generation !== screenGeneration) return;
  if (catalog.signed_out) return refresh();
  if (!catalog.ok) return show('kitchen:new', { error: catalog.message, retry: 'yes' });
  kitchenForm = Object.assign({ catalog, name: catalog.name, size: '', region: '' }, draft || {});
  show('kitchen:new', { ready: 'yes' });
  const input = document.querySelector('[data-kitchen-name]');
  input.value = kitchenForm.name;
  input.addEventListener('input', () => { kitchenForm.name = input.value; updateContinue(); });
  buildPicks('[data-sizes]', 'size', catalog.sizes, true);
  const anySize = catalog.sizes.length ? catalog.sizes[0].id : '';
  buildPicks('[data-regions]', 'region', catalog.regions[anySize] || [], false);
  drawPicks();
}

function firstEnabled(tiles, id) {
  const chosen = tiles.find((tile) => tile.id === id && tile.enabled);
  const fallback = tiles.find((tile) => tile.enabled);
  return (chosen || fallback || { id: '' }).id;
}

// Tiles are built once and updated in place, so a radio keeps its focus.
function buildPicks(selector, name, tiles, isSize) {
  const group = document.querySelector(selector);
  tiles.forEach((tile) => {
    const label = document.createElement('label');
    label.className = isSize ? 'pick' : 'pick pick-region';
    label.dataset.id = tile.id;
    const input = document.createElement('input');
    input.type = 'radio';
    input.name = name;
    input.value = tile.id;
    input.addEventListener('change', () => { kitchenForm[name] = tile.id; drawPicks(); });
    const top = document.createElement('span');
    top.className = 'pick-top';
    const mark = document.createElement('span');
    mark.className = isSize ? 'pick-dot' : 'ic ic-globe pick-globe';
    mark.setAttribute('aria-hidden', 'true');
    const title = document.createElement('span');
    title.className = 'pick-label';
    title.textContent = tile.label;
    top.append(mark, title);
    if (isSize) {
      const price = document.createElement('span');
      price.className = 'pick-price';
      price.textContent = tile.price;
      top.append(price);
    } else {
      const check = document.createElement('span');
      check.className = 'ic ic-check-circle pick-check';
      check.setAttribute('aria-hidden', 'true');
      top.append(check);
    }
    label.append(input, top);
    if (isSize && tile.line) {
      const line = document.createElement('span');
      line.className = 'pick-line';
      line.textContent = tile.line;
      label.append(line);
    }
    // A size has a price or a note, never both, so the note takes the price's place.
    const note = document.createElement('span');
    note.className = 'pick-note';
    (isSize ? top : label).append(note);
    group.append(label);
  });
}

function drawPicks() {
  const { catalog } = kitchenForm;
  kitchenForm.size = firstEnabled(catalog.sizes, kitchenForm.size);
  const regions = catalog.regions[kitchenForm.size] || [];
  kitchenForm.region = firstEnabled(regions, kitchenForm.region);
  const paint = (selector, tiles, chosen) => {
    document.querySelectorAll(`${selector} .pick`).forEach((label) => {
      const tile = tiles.find((t) => t.id === label.dataset.id) || { enabled: false, note: '' };
      const input = label.querySelector('input');
      input.disabled = !tile.enabled;
      input.checked = tile.enabled && tile.id === chosen;
      label.querySelector('.pick-note').textContent = tile.note;
    });
  };
  paint('[data-sizes]', catalog.sizes, kitchenForm.size);
  paint('[data-regions]', regions, kitchenForm.region);
  updateContinue();
}

function updateContinue() {
  document.querySelector('[data-action="continue-to-payment"]').disabled = !(
    kitchenForm.size && kitchenForm.region && kitchenForm.name.trim());
}

function showFormError(message) {
  const alert = document.querySelector('.kitchen .alert');
  alert.querySelector('[data-field="error"]').textContent = message;
  alert.querySelector('[data-action]').hidden = true;
  alert.hidden = false;
}

ACTIONS['new-kitchen'] = () => {
  reportPlace('cloud');
  return newKitchen(null);
};
ACTIONS['kitchen-back'] = () => refresh();

ACTIONS['continue-to-payment'] = async () => {
  const draft = { name: kitchenForm.name.trim(), size: kitchenForm.size, region: kitchenForm.region };
  const generation = screenGeneration;
  const started = await api().start_checkout(draft.name, draft.size, draft.region);
  if (generation !== screenGeneration) return;
  if (started.signed_out) return refresh();
  if (!started.ok) return showFormError(started.message);
  const size = kitchenForm.catalog.sizes.find((s) => s.id === draft.size);
  payment = { draft, size: size.label, price: size.money, kitchen: '' };
  waitForPayment();
};
