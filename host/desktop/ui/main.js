'use strict';

// Opening from the tray: a page drawn while hidden may be stale. Screens
// holding user input or a job are left alone.
window.eggie.handlers.window = (event) => {
  if (event.type !== 'shown') return;
  const screen = document.getElementById('screen').dataset.screen || '';
  if (screen === 'home' || screen === 'unreachable' || screen === 'unresponsive') refresh();
};

ACTIONS['go-home'] = () => refresh();

async function refresh() {
  stash = null;
  if (!busy.timer) setBusy(null);
  const generation = screenGeneration;
  let home;
  try {
    home = await api().home();
  } catch (error) {
    clearBusy();
    throw error;
  }
  if (generation !== screenGeneration) return;
  document.title = 'Eggie';
  // The bridge decided (view.screen_for); this only carries it out. An
  // action that cannot complete falls through to the screen it named.
  if (home.action === 'start_install') return ACTIONS['start-install'](null, home);
  if (home.action === 'start_runtime_update') return startRuntimeUpdate();
  if (home.action === 'load_kitchens') {
    const loaded = await api().load_kitchens();
    if (generation !== screenGeneration) return;
    if (loaded && loaded.ok) return refresh();
    // Asked once more, not refresh(): that would load again forever. This reply has the error.
    home = await api().home();
    if (generation !== screenGeneration) return;
  }
  if (home.screen === 'account') {
    signIn = null;
    return showAccount('');
  }
  // A reload forgets which button was pressed; the plain sign-in link works for both.
  if (home.screen === 'account:waiting') return beginSignIn(signIn ? signIn.mode : 'existing', false);
  if (home.screen === 'home') return drawHome(home);
  if (home.screen === 'connect') return showPicker(home.kitchen_id);
  show(home.screen, home);
  if (home.screen === 'where') {
    whileShowing(30000, watchForKitchens);
    showFromPrice();
  }
}

const screensLoaded = loadTemplates();
// Not part of what start() waits for: a handler that throws must not stop the first screen.
screensLoaded.then(() => {
  const { early } = window.eggie;
  window.eggie.early = null;
  early.forEach((event) => window.eggie.on(event));
});

async function start() {
  await screensLoaded;
  started = true;
  const route = window.location.hash.slice(1) || earlyRoute;
  // The tray reloads this page with #settings or #quit when the console was
  // showing; cleared so a later reload lands on Home.
  if (route && ROUTES[route]) {
    history.replaceState(null, '', window.location.pathname);
    return ROUTES[route]();
  }
  return refresh();
}

window.addEventListener('pywebviewready', start);
