'use strict';

// Every file of <template>s, next to the script and styles of the same screens.
const TEMPLATE_FILES = [
  'screens/account/account.html',
  'screens/home/where.html',
  'screens/home/home.html',
  'screens/cloud/new.html',
  'screens/cloud/setup.html',
  'screens/connect/picker.html',
  'screens/connect/connecting.html',
  'screens/connect/ready.html',
  'screens/install/install.html',
  'screens/updates/updates.html',
  'screens/settings/settings.html',
  'screens/vm/vm.html',
];

// The app's own files only: text from outside never goes through this parser.
async function loadTemplates() {
  const pages = await Promise.all(TEMPLATE_FILES.map(async (path) => {
    const reply = await fetch(path);
    if (!reply.ok) throw new Error(`could not load ${path}`);
    return new DOMParser().parseFromString(await reply.text(), 'text/html');
  }));
  pages.forEach((page) => document.body.append(...page.querySelectorAll('template')));
}
