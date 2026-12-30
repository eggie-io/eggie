'use strict';

const ACTIONS = {};

// These resolve as soon as the job starts; the screen only changes when the
// job's terminal event calls refresh(), so they stay busy until show().
const JOB_ACTIONS = new Set(['start-vm', 'stop-vm', 'restart-vm', 'repair', 'do-uninstall',
  'recover', 'recover-everything']);

function wire(root) {
  root.querySelectorAll('[data-action]').forEach((node) => {
    node.addEventListener('click', () => {
      const name = node.dataset.action;
      const result = ACTIONS[name](node);
      if (!result || typeof result.then !== 'function') return;
      setBusy(node);
      result.then(
        () => { if (!JOB_ACTIONS.has(name)) clearBusy(); },
        // Rethrown so the unhandledrejection notice still explains it.
        (error) => { clearBusy(); throw error; },
      );
    });
  });
}
