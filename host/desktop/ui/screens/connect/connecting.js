'use strict';

// The connect job the picker started.

let connecting = null;

// Events can beat start_connect()'s reply here; held until it names the job.
let connectEarly = [];

async function startConnect(agent, kitchen) {
  const started = await api().start_connect(agent.id, kitchen.id);
  if (!started.ok) return showNotice(started.message);
  connecting = {
    agent, kitchen, job: started.job, rows: started.rows,
    status: {}, message: {}, ended: '', error: '', lines: [], signIn: false,
  };
  const early = connectEarly.filter((event) => event.job === started.job);
  connectEarly = [];
  early.forEach(onConnectEvent);
  if (connecting) drawConnecting();
}

window.eggie.handlers.connect = (event) => {
  if (!connecting || connecting.job !== event.job) {
    connectEarly.push(event);
    return;
  }
  onConnectEvent(event);
  const screen = document.getElementById('screen').dataset.screen || '';
  // Parked under Settings or left for another screen: nothing to redraw.
  if (connecting && (screen === 'connect:running' || screen === 'connect:sign-in')) drawConnecting();
};

function onConnectEvent(event) {
  const c = connecting;
  if (event.type === 'step') {
    c.status[event.step] = event.status;
    c.message[event.step] = event.message;
    // 3d stays up once the sign-in began, so a failed one offers Try again there.
    if (event.step === 'agent' && event.status === 'running' && event.message === 'sign_in') c.signIn = true;
    if (event.step === 'agent' && event.status === 'done') c.signIn = false;
    return;
  }
  if (event.type === 'done') {
    const screen = document.getElementById('screen').dataset.screen || '';
    if (screen === 'connect' || screen.startsWith('connect:')) showReady(c.agent, c.kitchen, event.steps);
    else connecting = null;
    return;
  }
  if (event.type === 'signed_out') {
    connecting = null;
    const screen = document.getElementById('screen').dataset.screen || '';
    if (screen === 'connect' || screen.startsWith('connect:')) refresh();
    return;
  }
  if (event.type === 'failed' || event.type === 'crashed') {
    c.ended = 'failed';
    c.error = event.message || '';
    c.lines = event.lines || [];
  }
}

const ROW_WORDS = { running: 'Working…', done: 'Done', failed: 'Didn’t work' };

function drawConnecting() {
  const c = connecting;
  const ssh = c.rows.includes('check');
  const done = c.rows.filter((row) => c.status[row] === 'done').length;
  const common = { agent: c.agent.name, kitchen: c.kitchen.title, total: c.rows.length };
  if (c.signIn) {
    show('connect:sign-in', Object.assign(common, {
      step: c.rows.indexOf('agent') + 1, waiting: !c.ended, error: c.ended ? c.error : '',
    }));
    return;
  }
  show('connect:running', Object.assign(common, {
    done, working: !c.ended, failed: c.ended === 'failed', lines: c.lines.join('\n'),
    cloud: c.kitchen.kind === 'cloud', local: c.kitchen.kind === 'local', ssh, no_ssh: !ssh,
  }));
  let current = null;
  document.querySelectorAll('.connect-rows [data-row]').forEach((li) => {
    const row = li.dataset.row;
    li.hidden = !c.rows.includes(row);
    const status = c.status[row] || 'waiting';
    li.dataset.status = status;
    const waitingOnYou = status === 'running' && c.message[row] === 'approve';
    li.querySelector('.state').textContent = waitingOnYou ? 'Waiting for you in the browser'
      : ROW_WORDS[status] || '';
    if (status === 'failed' && c.error) li.append(el('span', 'detail', c.error));
    if (!li.hidden && !current && status !== 'done') current = li;
  });
  document.querySelector('[data-connect-current]').textContent = current
    ? current.querySelector('.label:not([hidden])').textContent : '';
  const bar = document.querySelector('.connecting .bar');
  bar.setAttribute('aria-valuemax', c.rows.length);
  bar.setAttribute('aria-valuenow', done);
  bar.querySelector('span').style.width = `${(done / c.rows.length) * 100}%`;
}

async function leaveConnecting(then) {
  connecting = null;
  await api().cancel_connect();
  return then();
}

ACTIONS['connect-cancel'] = () => leaveConnecting(() => showPicker(picker.kitchen.id));
ACTIONS['connect-leave'] = () => leaveConnecting(refresh);
ACTIONS['connect-back'] = () => leaveConnecting(() => showPicker(picker.kitchen.id));
ACTIONS['connect-retry'] = () => {
  const { agent, kitchen } = connecting;
  connecting = null;
  return startConnect(agent, kitchen);
};
ACTIONS['open-connect-page'] = () => api().open_connect_page();
