'use strict';

// Only the first-run choice counts; the same buttons on Home add the other place.
function reportPlace(place) {
  if (document.getElementById('screen').dataset.screen === 'where') api().place_chosen(place);
}

// 1c's and Home's price line; each reads fine without it if the catalog can't load.
// Kept once found, so Home's redraws don't ask the service again.
let fromPrice = '';

async function showFromPrice() {
  const line = document.querySelector('[data-from-price]');
  if (!fromPrice) {
    const catalog = await api().catalog();
    if (catalog.ok) fromPrice = catalog.from_price;
  }
  if (!line.isConnected || !fromPrice) return;
  line.querySelector('[data-field="from_price"]').textContent = fromPrice;
  line.hidden = false;
}

// A cloud kitchen made on the website meanwhile takes the page to Home.
async function watchForKitchens() {
  const loaded = await api().load_kitchens();
  if (!loaded || !loaded.ok) return;
  const home = await api().home();
  if (document.getElementById('screen').dataset.screen !== 'where') return;
  if (home.screen !== 'where' || home.action) refresh();
}
