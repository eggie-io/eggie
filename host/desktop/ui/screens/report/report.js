'use strict';

const REPORT_COPY = {
  offline: "We couldn't send the report. Check your internet connection and try again, or use Copy log and send us the text.",
  too_many: "You've sent several reports just now. Please try again in an hour.",
  not_set_up: "Sending reports isn't set up in this build. Use Copy log instead.",
  nothing: "There's nothing to send from here.",
  refused: "We couldn't send this report. Use Copy log and send us the text.",
};
// A second press can't fix these; every other failure reads as "not sent".
const REPORT_FINAL = new Set(['too_many', 'not_set_up', 'refused', 'no_report']);

function reportParts() {
  const root = document.querySelector('[data-report]');
  const part = (name) => root.querySelector(`[data-report-${name}]`);
  return { root, part };
}

// Lives outside #screen, so it is wired once here, not through wire().
function reportResult(text, retry) {
  const { part } = reportParts();
  const message = part('message');
  if (typeof text === 'string') {
    message.textContent = text;
  } else {
    message.replaceChildren(...text);
  }
  part('retry').hidden = !retry;
  part('form').hidden = true;
  part('result').hidden = false;
}

async function sendReport() {
  const { part } = reportParts();
  const send = part('send');
  const retry = part('retry');
  const error = part('error');
  const cancels = reportParts().root.querySelectorAll('[data-report-close]');
  error.hidden = true;
  send.disabled = true;
  retry.disabled = true;
  cancels.forEach((b) => { b.disabled = true; });
  const sendLabel = send.textContent;
  send.textContent = 'Sending…';
  let result;
  try {
    result = await api().send_report(part('share').checked, part('email').value);
  } catch (e) {
    result = { ok: false, reason: 'offline' };
  }
  send.disabled = false;
  retry.disabled = false;
  cancels.forEach((b) => { b.disabled = false; });
  send.textContent = sendLabel;
  if (result.ok) {
    return reportResult([
      document.createTextNode('Sent. Your report number is '),
      el('b', '', result.number),
      document.createTextNode('. Quote it if you write to us.'),
    ], false);
  }
  if (result.reason === 'bad_email') {
    error.textContent = "That doesn't look like an email address.";
    error.hidden = false;
    part('form').hidden = false;
    part('result').hidden = true;
    return part('email').focus();
  }
  const final = REPORT_FINAL.has(result.reason);
  const key = result.reason === 'no_report' ? 'nothing' : result.reason;
  reportResult(final ? REPORT_COPY[key] : REPORT_COPY.offline, !final);
}

ACTIONS['send-report'] = async (node) => {
  const { root, part } = reportParts();
  const text = node.closest('details.log, section, #notice').querySelector('pre').textContent;
  const preview = await api().report_preview(node.dataset.screen, text);
  part('form').hidden = !preview.ok;
  part('result').hidden = preview.ok;
  if (!preview.ok) {
    reportResult(REPORT_COPY.nothing, false);
  } else {
    part('text').textContent = preview.text;
    part('text').scrollTop = 0;
    part('share').checked = false;
    part('email').value = '';
    part('error').hidden = true;
    part('account').textContent = preview.signed_in ? preview.email : '';
    part('account').hidden = !preview.signed_in;
    root.dataset.signedIn = preview.signed_in ? 'yes' : '';
    part('typed').hidden = true;
  }
  root.showModal();
};

(() => {
  const { root, part } = reportParts();
  part('share').addEventListener('change', () => {
    part('typed').hidden = !part('share').checked || Boolean(root.dataset.signedIn);
  });
  part('send').addEventListener('click', sendReport);
  part('retry').addEventListener('click', sendReport);
  root.querySelectorAll('[data-report-close]').forEach((b) => b.addEventListener('click', () => root.close()));
})();
