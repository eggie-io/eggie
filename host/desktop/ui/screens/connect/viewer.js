'use strict';

// Opens fitted to the window; a click goes to the picture's own pixels, around the point clicked.
function openViewer(path, alt) {
  const viewer = document.querySelector('[data-viewer]');
  const stage = viewer.querySelector('[data-viewer-stage]');
  const img = el('img');
  img.src = path;
  img.alt = alt;
  const zoom = el('button', 'viewer-zoom');
  zoom.type = 'button';
  zoom.setAttribute('aria-label', 'Show full size');
  zoom.append(img);
  // Full size only helps while the picture is drawn smaller than its own pixels.
  const measure = () => {
    if (zoom.classList.contains('full')) return;
    const grows = img.naturalWidth > img.clientWidth + 1;
    zoom.classList.toggle('grows', grows);
    zoom.setAttribute('aria-disabled', String(!grows));
  };
  img.addEventListener('load', measure);
  const resized = new ResizeObserver(measure);
  resized.observe(stage);
  viewer.addEventListener('close', () => resized.disconnect(), { once: true });
  zoom.addEventListener('click', (event) => {
    const full = zoom.classList.contains('full');
    if (event.detail > 1 || (!full && !zoom.classList.contains('grows'))) return;
    const box = img.getBoundingClientRect();
    // A keyboard press has no point: zoom on the middle.
    const x = event.detail ? (event.clientX - box.left) / box.width : 0.5;
    const y = event.detail ? (event.clientY - box.top) / box.height : 0.5;
    zoom.classList.toggle('full', !full);
    zoom.setAttribute('aria-label', full ? 'Show full size' : 'Fit to window');
    if (full) return measure();
    stage.scrollLeft = x * stage.scrollWidth - stage.clientWidth / 2;
    stage.scrollTop = y * stage.scrollHeight - stage.clientHeight / 2;
  });
  viewer.setAttribute('aria-label', alt);
  stage.replaceChildren(zoom);
  viewer.showModal();
}

ACTIONS['close-viewer'] = () => document.querySelector('[data-viewer]').close();
