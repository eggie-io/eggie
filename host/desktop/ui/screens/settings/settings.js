'use strict';

ACTIONS['settings'] = async () => {
  const settings = await api().get_settings();
  show('settings', {
    unavailable: settings.autostart_available ? '' : 'yes', error: '',
    signed_in: settings.signed_in, email: settings.email, vm_exists: settings.vm_exists,
    no_email: settings.signed_in && !settings.email,
  });
  const box = document.querySelector('[data-setting="autostart"]');
  box.checked = settings.autostart;
  box.disabled = !settings.autostart_available;
};

function askSignOut(asking) {
  document.querySelector('[data-sign-out]').hidden = !asking;
  document.querySelector('[data-action="sign-out-ask"]').disabled = asking;
}
ACTIONS['sign-out-ask'] = () => askSignOut(true);
ACTIONS['sign-out-cancel'] = () => askSignOut(false);
ACTIONS['sign-out'] = async () => {
  await api().sign_out();
  signIn = null;
  return refresh();
};

ACTIONS['toggle-autostart'] = async (node) => {
  let error = '';
  try {
    const result = await api().set_autostart(node.checked);
    if (!result.ok) error = result.error;
  } finally {
    // Re-read rather than trust the click: the OS has the final say, and a
    // rejected call must not leave the box in the clicked state.
    try {
      node.checked = (await api().get_settings()).autostart;
    } catch (_) {
      node.checked = !node.checked;
    }
    document.querySelector('[data-field="error"]').textContent = error;
  }
};

async function startQuit(force) {
  const result = await api().quit(force);
  if (result.confirm) return show('quit-confirm', {});
  show('quitting', {});
}

ACTIONS['quit-anyway'] = () => startQuit(true);
ACTIONS['quit-cancel'] = () => { if (!restoreScreen()) return refresh(); };
ACTIONS['settings-back'] = () => { if (!restoreScreen()) return refresh(); };
