'use strict';

// stashScreen() leaves #screen empty until the route draws; a rejected bridge
// call must put the parked screen back (the rejection still reaches #notice).
async function fromTray(go) {
  stashScreen();
  try {
    return await go();
  } catch (error) {
    if (!restoreScreen() && !document.getElementById('screen').hasChildNodes()) refresh();
    throw error;
  }
}

const JOB_SCREENS = new Set(['install:running', 'runtime-update:running', 'connect:running',
  'connect:sign-in', 'app-update:running', 'quitting']);

const ROUTES = {
  'settings': () => fromTray(ACTIONS.settings),
  'quit': () => fromTray(() => startQuit(false)),
  // An eggie:// link: Home reads its kitchen (view.screen_for) and shows the picker.
  // Never over a job's screen: the job would carry on with nothing showing it.
  'link': () => (JOB_SCREENS.has(document.getElementById('screen').dataset.screen) ? null : refresh()),
};

// A route that lands before start() waits for it: two refresh() calls racing
// would draw Home over the linked picker.
let started = false;
let earlyRoute = null;

window.eggie.route = (name) => {
  if (!started) { earlyRoute = name; return; }
  const go = ROUTES[name];
  if (go) go();
};
