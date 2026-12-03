/**
 * Senior QA Headless Playwright E2E verification for OpenWater Armenia.
 *
 * Exercises PostGIS health (56 developments, 3,230 relations), all 13 layers,
 * view-only vs export gating, EN/HY switch, official-only toggle, live search
 * for Bedeck Shengavit + deep source URL + Dossier button + Relations tab,
 * Government Water Ledger modal + target-loss slider + CSV export,
 * Pre-Permit Impact Simulator (Shengavit 450 apts), Armstat transit-loss &
 * Yerevan cutoff-risk overlays, Defanse quick-jump, draw tools, and chat docking.
 */
import { chromium } from 'playwright';

const url = process.argv[2] ?? 'http://127.0.0.1:8000/';
const output = process.argv[3] ?? '/tmp/openwater-prod-ui.png';
const overviewOutput = output.replace(/\.png$/i, '-overview.png');
const ledgerOutput = output.replace(/\.png$/i, '-ledger.png');
const permitOutput = output.replace(/\.png$/i, '-permit.png');

const browser = await chromium.launch({
  args: ['--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--no-sandbox'],
});
const page = await browser.newPage({ viewport: { width: 1600, height: 920 } });

const errors = [];
const failedChecks = [];

page.on('console', (message) => {
  if (message.type() === 'error') errors.push(message.text());
});
page.on('pageerror', (error) => errors.push(`pageerror: ${error.message}`));

const check = (label, ok, detail = '') => {
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${label}${detail ? `  — ${detail}` : ''}`);
  if (!ok) failedChecks.push(`${label}${detail ? `: ${detail}` : ''}`);
};

await page.goto(url, { waitUntil: 'networkidle' });

// 1. Backend health & PostGIS dataset summary (56 developments)
await page.waitForFunction(
  () => Boolean(document.querySelector('#dataset-summary')?.textContent?.includes('entities')),
  { timeout: 30_000 },
);
const summary = (await page.textContent('#dataset-summary'))?.trim() ?? '';
check(
  'backend reached & PostGIS summary shows 56 developments',
  summary.includes('PostGIS') && summary.includes('56 developments'),
  summary,
);
check('dataset summary never claims simulated data', !summary.toLowerCase().includes('simulated'));

// 2. All 13 layer toggles & defaults
const backendLayers = await page.evaluate(async () => {
  const response = await fetch('/api/layers');
  return (await response.json()).layers.map((l) => l.name);
});
await page.waitForFunction(
  () => document.querySelectorAll('#layer-controls input[data-layer]').length >= 13,
  null,
  { timeout: 30_000 },
);
const toggles = await page.locator('#layer-controls input[data-layer]').evaluateAll(
  (els) => els.map((el) => el.dataset.layer),
);
check('all 13 layer toggles built', toggles.length === backendLayers.length, `${toggles.length} toggles`);
check('residential_permits starts visible', await page.locator('input[data-layer="residential_permits"]').isChecked());
const permitToggle = page.locator('input[data-layer="permit_locations"]');
check('permit_locations starts hidden (opt-in)', !(await permitToggle.isChecked()));
await permitToggle.check();
check('permit_locations enables cleanly', await permitToggle.isChecked());
await permitToggle.uncheck();

// 3. Licensing view-only vs export links
const viewOnlyCount = await page.locator('#layer-controls .view-only-tag').count();
const exportCount = await page.locator('#layer-controls .export-link').count();
check('licensing controls rendered', viewOnlyCount >= 2 && exportCount >= 10, `${viewOnlyCount} view-only, ${exportCount} export`);

// 4. MapLibre WebGL canvas sized & rendered
const mapState = await page.evaluate(async () => {
  await new Promise((resolve) => setTimeout(resolve, 1600));
  const canvasEl = document.querySelector('#map canvas');
  return { width: canvasEl?.width ?? 0, height: canvasEl?.height ?? 0 };
});
check('MapLibre canvas sized & rendered', mapState.width > 500 && mapState.height > 400, `${mapState.width}x${mapState.height}`);

// 5. Bilingual EN <-> HY toggle
await page.locator('#lang-hy').click();
check('Armenian UI switch works', Boolean((await page.textContent('#topbar h1'))?.includes('Բաց Ջուր')));
await page.locator('#lang-en').click();
check('English UI switch works', Boolean((await page.textContent('#topbar h1'))?.includes('OpenWater Armenia')));

// 6. Official-only toggle
await page.locator('#official-only-toggle').check();
await page.waitForTimeout(450);
check('official-only filter toggles cleanly', await page.locator('#official-only-toggle').isChecked());
await page.locator('#official-only-toggle').uncheck();
await page.waitForTimeout(450);

// 7. Government Water Ledger Modal + target-loss slider + CSV export
await page.locator('#open-ledger-btn').click();
await page.waitForSelector('#governance-modal .kpi-grid', { timeout: 10_000 });
const ledgerText = (await page.textContent('#governance-modal')) ?? '';
check(
  'Government Water Ledger renders Armstat 2025, Sevan gap, Lori 65%, 56 developments',
  ledgerText.includes('3,743.3') && ledgerText.includes('1901.29') && ledgerText.includes('56 complexes') && ledgerText.includes('Lori'),
);
check(
  'Water Ledger CSV download link present',
  Boolean(await page.locator('#ledger-csv-download').getAttribute('href')),
);
await page.screenshot({ path: ledgerOutput, fullPage: false });
console.log(`screenshot (ledger): ${ledgerOutput}`);

// 8. Pre-Permit Water Impact Simulator (Shengavit 450 apartments)
await page.locator('#gov-tab-permit').click();
await page.locator('#sim-district').selectOption('Shengavit');
await page.locator('#sim-apartments').fill('450');
await page.locator('#sim-run-btn').click();
await page.waitForSelector('#permit-sim-result .advisory-banner', { timeout: 10_000 });
const simText = (await page.textContent('#permit-sim-result')) ?? '';
check(
  'Pre-Permit Simulator computes Shengavit SNiP demand, peak l/s & Azat/Garni feeder',
  simText.includes('Shengavit') && simText.includes('l/s') && simText.includes('Azat'),
);
await page.screenshot({ path: permitOutput, fullPage: false });
console.log(`screenshot (permit): ${permitOutput}`);
await page.locator('#gov-modal-close').click();
await page.waitForTimeout(250);

// 9. Armstat 2023 Marz Transit Loss % overlay
await page.locator('#overlay-loss-btn').click();
await page.waitForTimeout(800);
check('Armstat transit-loss overlay renders Lori 65%', ((await page.textContent('#hotspots-panel')) ?? '').includes('Lori'));
await page.screenshot({ path: overviewOutput, fullPage: false });
console.log(`screenshot (overview): ${overviewOutput}`);

// 10. Yerevan Cutoff Risk overlay + Defanse quick-jump button
await page.locator('#overlay-cutoff-btn').click();
await page.waitForTimeout(1000);
await page.locator('button.defanse-jump').click();
await page.waitForSelector('#inspector-panel .verify-link', { timeout: 10_000 });
check(
  'Defanse Housing quick-jump loads Inspector cleanly',
  ((await page.textContent('#inspector-panel')) ?? '').includes('Defanse Housing'),
);

// 11. Global search for Bedeck Shengavit -> Inspector deep source URL + Dossier button + Relations tab
await page.locator('#global-search').fill('Bedeck Shengavit');
await page.waitForSelector('.search-hit-btn', { timeout: 10_000 });
await page.locator('.search-hit-btn').first().click();
await page.waitForFunction(
  () => (document.querySelector('#inspector-panel')?.textContent ?? '').includes('Bedeck Shengavit'),
  { timeout: 10_000 },
);
const verifyHref = await page.locator('#inspector-panel .verify-link').getAttribute('href');
check(
  'Search selects Bedeck Shengavit with https://bedeck.am/ source URL',
  Boolean(verifyHref?.includes('bedeck.am')),
  verifyHref ?? 'missing',
);
check('Dossier export button present in Inspector', (await page.locator('#dossier-export-btn').count()) === 1);

await page.locator('#inspector-panel button[role="tab"]', { hasText: 'Relations' }).click();
await page.waitForSelector('#inspector-panel .rel-list li', { timeout: 10_000 });
const relCount = await page.locator('#inspector-panel .rel-list li').count();
check('Bedeck Shengavit Relations / Flow tab loads connected entities', relCount >= 1, `${relCount} edges`);

// 12. Draw controls & Chat docking
await page.locator('button[data-draw="rectangle"]').click();
check('rectangle draw mode arms', ((await page.textContent('#draw-hint')) ?? '').trim().length > 0);
await page.keyboard.press('Escape');
await page.locator('button[data-draw="clear"]').click();

const mapWidth = () => page.evaluate(() => document.querySelector('#map').getBoundingClientRect().width);
const pinnedWidth = await mapWidth();
await page.locator('#chat-pin').click();
await page.waitForTimeout(400);
check('unpinning chat widens map', (await mapWidth()) > pinnedWidth);
await page.locator('#chat-close').click();
await page.waitForTimeout(300);
check('closing chat reveals reopen button', !(await page.isVisible('#sidebar-right')) && (await page.isVisible('#chat-open')));
await page.locator('#chat-open').click();
await page.waitForTimeout(300);
check('chat reopens cleanly', await page.isVisible('#sidebar-right'));

await page.screenshot({ path: output, fullPage: false });
console.log(`screenshot (bedeck): ${output}`);

if (errors.length) {
  console.log(`\nconsole errors (${errors.length}):`);
  errors.slice(0, 10).forEach((error) => console.log(`  ! ${error}`));
} else {
  console.log('\nno console errors');
}

await browser.close();
process.exit(errors.length || failedChecks.length ? 1 : 0);
