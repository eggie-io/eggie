'use strict';

// Returns nothing so wire() doesn't put the busy spinner over a copy.
function copyFrom(node, source) {
  const idle = node.dataset.idle || (node.dataset.idle = node.textContent);
  const label = (text) => {
    node.textContent = text;
    clearTimeout(node.resetTimer);
    node.resetTimer = setTimeout(() => { node.textContent = idle; }, 2500);
  };
  // execCommand is the fallback for a webview that refuses the async
  // clipboard; if both fail the text stays selected for a keyboard copy.
  const fallback = () => {
    const range = document.createRange();
    range.selectNodeContents(source);
    const selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    let copied = false;
    try { copied = document.execCommand('copy'); } catch (error) { copied = false; }
    label(copied ? 'Copied' : 'Selected \u2014 copy it with your keyboard');
  };
  const text = source.textContent;
  if (!navigator.clipboard) return fallback();
  navigator.clipboard.writeText(text).then(() => label('Copied'), fallback);
}
ACTIONS['copy-log'] = (node) => {
  copyFrom(node, node.closest('details.log, section, #notice').querySelector('pre'));
};

ACTIONS['copy-details'] = (node) => {
  copyFrom(node, node.closest('.kcard').querySelector('[data-copy-source]'));
};
