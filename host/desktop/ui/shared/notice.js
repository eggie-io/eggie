'use strict';

// #notice sits outside #screen (a sibling in the body, not inside any
// <template>) so it survives show()'s wholesale replaceChildren -- a crash
// bouncing the user Home must not also erase the reason it happened.
function showNotice(message) {
  // textContent: this is exception text from a subprocess inside the VM.
  document.getElementById('notice-detail').textContent = String(message || '');
  document.getElementById('notice').hidden = false;
}

// Every bridge call is a promise. A rejected one -- JobBusy from a double
// click, or a provider that threw -- would otherwise make the button do
// nothing at all, with nothing on screen to explain it.
window.addEventListener('unhandledrejection', (event) => {
  showNotice(event.reason && event.reason.message ? event.reason.message : event.reason);
});

ACTIONS['dismiss-notice'] = () => { document.getElementById('notice').hidden = true; };

// #notice lives outside #screen, so show()'s wire() -- which only ever runs
// against the freshly-swapped-in screen root -- never reaches it. Wired once,
// here, since the script tag runs after the body has parsed.
wire(document.getElementById('notice'));
