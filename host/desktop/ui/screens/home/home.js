'use strict';

// A card from a <template data-card>, filled and wired before it joins the page.
function card(name, data, kitchenId) {
  const part = document.querySelector(`template[data-card="${name}"]`).content.cloneNode(true);
  part.querySelectorAll('[data-kitchen]').forEach((node) => { node.dataset.kitchen = kitchenId || ''; });
  fill(part, data);
  wire(part);
  return part;
}

function agentChip(name) {
  const chip = document.createElement('span');
  chip.className = 'badge badge-running';
  const icon = document.createElement('span');
  icon.className = 'ic ic-check-circle';
  icon.setAttribute('aria-hidden', 'true');
  const label = document.createElement('span');
  label.textContent = name;
  chip.append(icon, label);
  return chip;
}

// `agents` are the names of the card's connected agents (api.home()).
// With none yet, Connect an agent is the card's main button.
function withAgents(name, data, kitchenId, agents, canConnect) {
  const has = agents.length > 0;
  const part = card(name, Object.assign(data, {
    has_agents: has, no_agents: !has, can_connect: canConnect, agents_row: has || canConnect,
  }), kitchenId);
  part.querySelector('[data-chips]').append(...agents.map(agentChip));
  if (!has) part.querySelector('[data-action="connect-kitchen"]').className = 'btn-primary btn-sm';
  return part;
}

function cloudCard(kitchen) {
  const opensSetup = kitchen.state === 'getting_ready' || kitchen.state === 'failed';
  const data = Object.assign({}, kitchen, {
    [kitchen.state]: true, opens_setup: opensSetup, plain_title: !opensSetup,
    host_line: kitchen.state !== 'getting_ready' && kitchen.line,
  });
  return withAgents('cloud', data, kitchen.id, kitchen.agents || [], kitchen.can_connect);
}

// The full screen a failed local card's Try again opens (view.local_repair), or null.
let localRepair = null;

function localCard(local, home) {
  const failed = local.state === 'failed';
  const detail = local.repair_message || home.problem;
  localRepair = failed && local.repair ? { name: local.repair, detail } : null;
  const data = {
    [local.state]: true, problem: detail, error: failed && detail,
    repair: Boolean(localRepair), restart: failed && !localRepair,
  };
  // This computer can always be picked; 3a says when it can't take an agent yet.
  return withAgents('local', data, 'local', local.agents || [], local.state !== 'setting_up');
}

ACTIONS['open-repair'] = () => {
  if (!localRepair) return refresh();
  show(localRepair.name, { problem: localRepair.detail, message: localRepair.detail });
};

function drawHome(home) {
  const view = home.home;
  show('home', Object.assign({}, home, view));
  localRepair = null;
  const list = document.querySelector('[data-cards]');
  view.cards.forEach((kitchen) => {
    list.append(kitchen.kind === 'local' ? localCard(kitchen, home) : cloudCard(kitchen));
  });
  if (view.missing) list.append(card(`add-${view.missing}`, {}));
  if (view.missing === 'cloud') showFromPrice();
  const delay = view.poll_seconds * 1000;
  // A pressed card button is waiting on its job, whose refresh() redraws.
  const pressed = () => busy.node && busy.node.isConnected;
  pollWhileShowing(delay, async (node) => {
    if (pressed()) return delay;
    await api().load_kitchens();
    const next = await api().home();
    if (!node.isConnected) return stash && stash.nodes.contains(node) ? delay : null;
    if (pressed()) return delay;
    if (next.screen !== 'home' || next.action) {
      refresh();
      return null;
    }
    const root = document.getElementById('screen');
    const top = root.scrollTop;
    drawHome(next);
    root.scrollTop = top;
    return null;
  });
}

ACTIONS['retry-kitchens'] = async () => {
  await api().load_kitchens();
  return refresh();
};
ACTIONS['open-cloud-console'] = (node) => api().open_cloud_console(node.dataset.kitchen);
ACTIONS['kitchen-setup'] = (node) => showSetup(node.dataset.kitchen);
ACTIONS['connect-kitchen'] = (node) => showPicker(node.dataset.kitchen);

ACTIONS['enter-console'] = async () => {
  const result = await api().enter_console();
  if (result.ok) window.location.assign(result.url);
  else showNotice(result.message);
};
