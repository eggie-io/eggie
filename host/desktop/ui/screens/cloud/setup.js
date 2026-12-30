'use strict';

let setupKitchen = '';

// A cancelled payment or a closed tab looks the same as one still open, so
// this never gives up; Back is the way out.
function waitForPayment() {
  show('kitchen:setup', { waiting: 'yes' });
  pollWhileShowing(3000, async (node) => {
    const status = await api().checkout_status();
    if (!node.isConnected) return 3000;
    if (status.state === 'found') {
      payment.kitchen = status.kitchen_id;
      showSetup(status.kitchen_id);
      return null;
    }
    if (status.state === 'signed_out') {
      refresh();
      return null;
    }
    return status.state === 'waiting' ? status.wait * 1000 : null;
  });
}

ACTIONS['open-checkout-page'] = () => api().open_checkout_page();
ACTIONS['checkout-back'] = async () => {
  await api().cancel_checkout();
  return newKitchen(payment ? payment.draft : null);
};

async function showSetup(kitchenId) {
  const generation = screenGeneration;
  const kitchen = await api().kitchen(kitchenId);
  if (generation !== screenGeneration) return;
  if (!kitchen.ok) {
    if (!kitchen.signed_out) showNotice(kitchen.message);
    return refresh();
  }
  if (kitchen.state === 'running') return showPicker(kitchen.id);
  const paid = payment && payment.kitchen === kitchenId ? payment : {};
  setupKitchen = kitchen.id;
  show('kitchen:setup', {
    setting_up: 'yes', title: kitchen.title, steps_done: kitchen.steps_done,
    where_line: [kitchen.region_label, kitchen.size_label].filter(Boolean).join(' · '),
    paid_size: paid.size || '', paid_price: paid.price || '',
  });
  drawSetup(kitchen);
  pollWhileShowing(3000, async (node) => {
    const next = await api().kitchen(kitchenId);
    if (!node.isConnected) return 3000;
    if (next.signed_out) {
      refresh();
      return null;
    }
    document.querySelector('[data-field="offline"]').textContent = next.ok ? '' : next.message;
    if (!next.ok) return 3000;
    if (next.state === 'running') {
      showPicker(next.id);
      return null;
    }
    if (next.state === 'stopped' || next.state === 'other') {
      refresh();
      return null;
    }
    drawSetup(next);
    return 3000;
  });
}

function drawSetup(kitchen) {
  let current = null;
  document.querySelectorAll('[data-setup-rows] .row-step').forEach((li, i) => {
    const status = kitchen.rows[i];
    li.dataset.status = status;
    li.querySelector('.state').textContent = (
      status === 'running' && kitchen.slow_boot ? 'Can take a minute' : '');
    li.querySelector('.detail')?.remove();
    if (status === 'failed' && kitchen.last_error) {
      const detail = document.createElement('span');
      detail.className = 'detail';
      detail.textContent = kitchen.last_error;
      li.append(detail);
    }
    if (!current && status !== 'done') current = li;
  });
  document.querySelector('[data-setup-current]').textContent = (
    current ? current.querySelector('.label').textContent : '');
  document.querySelector('[data-field="title"]').textContent = kitchen.title;
  document.querySelector('[data-field="steps_done"]').textContent = kitchen.steps_done;
  const bar = document.querySelector('.setup-card .bar');
  bar.setAttribute('aria-valuenow', kitchen.steps_done);
  bar.querySelector('span').style.width = `${(kitchen.steps_done / kitchen.rows.length) * 100}%`;
  document.querySelector('[data-action="open-kitchen-page"]').hidden = kitchen.state !== 'failed';
}

ACTIONS['open-kitchen-page'] = () => api().open_kitchen_page(setupKitchen);
