'use strict';

ACTIONS['check-updates'] = async () => {
  const result = await api().check_app_update();
  show('updates', Object.assign({ none: result.available ? '' : 'yes' }, result));
};

ACTIONS['app-update'] = async () => {
  const started = await api().start_app_update();
  if (started.ok === false) return refresh();
  show('app-update:running', { available: started.version });
};

window.eggie.handlers.app_update = (event) => {
  // The launch-time check usually lands after Home has drawn. Only Home is
  // redrawn: refreshing elsewhere would throw the user off their screen.
  if (event.type === 'available') {
    const screen = document.getElementById('screen').dataset.screen || '';
    if (screen === 'home') refresh();
    return;
  }
  if (event.type === 'progress') {
    const bar = document.querySelector('[data-field="fraction"]');
    if (bar && event.total) bar.style.width = `${Math.round((event.done / event.total) * 100)}%`;
    return;
  }
  // 'done' needs nothing: the window is closing.
  if (event.type === 'crashed') { showNotice(event.message); refresh(); }
};

async function startRuntimeUpdate() {
  show('runtime-update:running', {});
  await api().start_runtime_update();
}

ACTIONS['retry-runtime-update'] = () => startRuntimeUpdate();
JOB_ACTIONS.add('retry-runtime-update');

window.eggie.handlers.runtime_update = (event) => {
  if (event.type === 'progress' || event.type === 'stage') return;
  if (event.type === 'crashed') return show('runtime-update:failed', { message: event.message });
  refresh();
};
