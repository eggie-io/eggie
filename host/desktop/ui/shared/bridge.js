'use strict';

// The one global Python reaches, and the one place a pushed event lands.
// Handlers register by event kind; an unknown kind is ignored rather than
// thrown, so an older UI paired with a newer bridge degrades quietly.
window.eggie = {
  handlers: {},
  // Events that land before the screens have loaded; main.js plays them back.
  early: [],
  on(event) {
    if (this.early) {
      this.early.push(event);
      return;
    }
    const handler = this.handlers[event.kind];
    if (handler) handler(event);
  },
};

const api = () => window.pywebview.api;
