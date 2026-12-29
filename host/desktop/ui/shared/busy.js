'use strict';

let busy = { timer: null, node: null };

function setBusy(node) {
  clearBusy();
  // Disabled at once so a second click can't hit JobBusy; the spinner waits
  // so a fast call doesn't flash one.
  if (node) node.disabled = true;
  busy = {
    node,
    timer: setTimeout(() => {
      document.getElementById('busy').hidden = false;
      if (node) node.setAttribute('aria-busy', 'true');
    }, 150),
  };
}

function clearBusy() {
  clearTimeout(busy.timer);
  document.getElementById('busy').hidden = true;
  if (busy.node) {
    busy.node.disabled = false;
    busy.node.removeAttribute('aria-busy');
  }
  busy = { timer: null, node: null };
}
