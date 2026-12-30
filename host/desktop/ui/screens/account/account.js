'use strict';

// The code the window is waiting on, and which button asked for it: "Open
// the page again" and the QR code reopen that same address.
let signIn = null;

const SIGN_IN_ENDED = {
  expired: 'That code ran out before it was approved.',
  denied: 'The sign-in was denied in the browser.',
};

// The push and the watcher can both report one sign-in: once per drawn screen.
let signedInAt = -1;

function onSignedIn() {
  if (signedInAt === screenGeneration) return;
  signedInAt = screenGeneration;
  signIn = null;
  refresh();
}

// `eggie login` in a terminal signs this window in too; nothing is pushed for it.
function watchForSignIn() {
  const generation = screenGeneration;
  whileShowing(3000, async () => {
    if (await api().signed_in() && generation === screenGeneration) onSignedIn();
  });
}

function showAccount(reason) {
  show('account', { reason });
  api().account_screen_shown();
  watchForSignIn();
}

async function beginSignIn(mode, openPage) {
  const generation = screenGeneration;
  const started = await api().start_sign_in(mode);
  if (generation !== screenGeneration) return;
  if (!started.ok) return showAccount(started.message);
  signIn = {
    mode, url: started.url, code: started.user_code,
    until: Date.now() + started.expires_in * 1000,
  };
  if (openPage) await api().open_sign_in_page();
  if (generation !== screenGeneration) return;
  showWaiting();
}

function minutesLeft() {
  const minutes = Math.max(1, Math.ceil((signIn.until - Date.now()) / 60000));
  return minutes === 1 ? '1 more minute' : `${minutes} more minutes`;
}

function showWaiting() {
  show('account:waiting', {
    user_code: signIn.code, minutes: minutesLeft(),
    create: signIn.mode === 'create', existing: signIn.mode !== 'create',
  });
  drawQr(document.querySelector('[data-qr]'), signIn.url);
  whileShowing(15000, () => {
    document.querySelector('[data-field="minutes"]').textContent = minutesLeft();
  });
  watchForSignIn();
}

// Whole modules only, or the code blurs on a fractional device pixel ratio.
function drawQr(canvas, text) {
  const code = qrcode(0, 'M');
  code.addData(text);
  code.make();
  const modules = code.getModuleCount();
  const quiet = 2;
  const cells = modules + quiet * 2;
  const ratio = window.devicePixelRatio || 1;
  const scale = Math.max(1, Math.floor((84 * ratio) / cells));
  const size = cells * scale;
  canvas.width = size;
  canvas.height = size;
  canvas.style.width = `${size / ratio}px`;
  canvas.style.height = `${size / ratio}px`;
  const context = canvas.getContext('2d');
  context.fillStyle = '#ffffff';
  context.fillRect(0, 0, size, size);
  context.fillStyle = '#1d1829';
  for (let row = 0; row < modules; row += 1) {
    for (let col = 0; col < modules; col += 1) {
      if (code.isDark(row, col)) {
        context.fillRect((col + quiet) * scale, (row + quiet) * scale, scale, scale);
      }
    }
  }
}

ACTIONS['create-account'] = () => beginSignIn('create', true);
ACTIONS['existing-account'] = () => beginSignIn('existing', true);
ACTIONS['open-sign-in-page'] = () => api().open_sign_in_page();
// The code stays pending: pressing either button again reuses it.
ACTIONS['sign-in-back'] = () => showAccount('');

window.eggie.handlers.account = (event) => {
  signIn = null;
  const screen = document.getElementById('screen').dataset.screen || '';
  // Over Settings from the tray: Back must redraw, not restore the old 1b.
  if (screen !== 'account' && screen !== 'account:waiting') {
    stash = null;
    return;
  }
  if (event.type === 'signed_in') return onSignedIn();
  showAccount(SIGN_IN_ENDED[event.type] || '');
};
