'use strict';

ACTIONS['doctor'] = async () => show('doctor', await api().doctor());

ACTIONS['repair'] = async () => { await api().start_repair(); };
ACTIONS['start-vm'] = async () => { await api().start_vm(); };
ACTIONS['stop-vm'] = async () => { await api().stop_vm(); };
ACTIONS['restart-vm'] = async () => { await api().restart_vm(); };
ACTIONS['recover'] = async () => { await api().recover_vm(false); };
ACTIONS['recover-everything'] = async () => { await api().recover_vm(true); };

ACTIONS['uninstall'] = () => show('uninstall-confirm', {});
ACTIONS['do-uninstall'] = async () => {
  const purge = document.querySelector('input[name="purge"]').checked;
  await api().start_uninstall(purge);
};

window.eggie.handlers.vm = (event) => {
  if (event.type === 'progress') return;
  if (event.type === 'crashed') showNotice(event.message);
  refresh();
};
window.eggie.handlers.background_start = () => {
  const screen = document.getElementById('screen').dataset.screen || '';
  if (screen === 'home' || screen === 'unreachable' || screen === 'unresponsive') refresh();
};

window.eggie.handlers.repair = (event) => {
  if (event.type === 'progress') return;
  // 'stage' events (bootstrap, connect) mark progress mid-repair, not the
  // end of the job -- refreshing on one re-renders the screen as though
  // repair did nothing, and a second click then rejects on JobBusy.
  if (event.type === 'stage') return;
  if (event.type === 'crashed') showNotice(event.message);
  refresh();
};

window.eggie.handlers.recover = (event) => {
  // The wider restart stops more than this machine, so it is offered, never
  // taken; if even that fails, the probe lands back on the unresponsive screen.
  if (event.type === 'unresponsive' && !event.everything) return show('recover-confirm', event);
  if (event.type === 'unresponsive' || event.type === 'crashed') showNotice(event.message);
  refresh();
};
window.eggie.handlers.uninstall = (event) => {
  if (event.type === 'crashed') showNotice(event.message);
  refresh();
};
