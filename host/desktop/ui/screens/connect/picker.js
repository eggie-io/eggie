'use strict';

// The picker's last agents() reply.
let picker = null;

const TARGET_STATES = {
  stopped: 'Stopped', getting_ready: 'Getting ready', failed: 'Didn’t start', other: 'Not running',
};

async function showPicker(kitchenId) {
  const generation = screenGeneration;
  const reply = await api().agents(kitchenId);
  if (generation !== screenGeneration) return;
  if (!reply.ok) return refresh();
  picker = reply;
  const { kitchen } = reply;
  show('connect', { kitchen: kitchen.title, not_running: !kitchen.enabled });
  const select = document.querySelector('[data-targets]');
  reply.targets.forEach((target) => {
    const option = el('option', '', target.enabled ? target.title
      : `${target.title} · ${TARGET_STATES[target.state] || TARGET_STATES.other}`);
    option.value = target.id;
    option.disabled = !target.enabled;
    option.selected = target.id === kitchen.id;
    select.append(option);
  });
  select.addEventListener('change', () => showPicker(select.value));
  const list = document.querySelector('[data-agent-cards]');
  reply.cards.forEach((agent) => list.append(agentCard(agent, kitchen)));
}

function agentCard(agent, kitchen) {
  const part = document.querySelector('template[data-card="agent"]').content.cloneNode(true);
  part.querySelectorAll('[data-agent]').forEach((node) => { node.dataset.agent = agent.id; });
  part.querySelector('[data-icon]').src = mediaPath(agent.icon);
  fill(part, Object.assign({}, agent, { [agent.state]: true, kitchen: kitchen.title }));
  part.querySelector('[data-action="pick-agent"]').disabled = !kitchen.enabled;
  wire(part);
  return part;
}

// Paths come from the bridge's checked manifests; anything else loads nothing.
function mediaPath(path) {
  return /^agents\/[a-z0-9][a-z0-9-]*\/[a-z0-9][a-z0-9._/-]*$/.test(path || '') ? path : '';
}

function pickedAgent(node) {
  return picker.cards.find((agent) => agent.id === node.dataset.agent);
}

// A connected card connects again too: the kitchen may have dropped this computer's key.
ACTIONS['pick-agent'] = (node) => startConnect(pickedAgent(node), picker.kitchen);
ACTIONS['get-agent'] = (node) => api().open_agent_download(node.dataset.agent || ready.agent.id);
