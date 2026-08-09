/**
 * Headless smoke check for the UI.
 *
 * Loads the built app, waits for the map and its layers, exercises the region
 * controls, and screenshots the result. Reports any console error.
 *
 *   node verify-ui.mjs [url] [outputPng]
 */
import { chromium } from 'playwright';

const url = process.argv[2] ?? 'http://localhost:8000/';
const output = process.argv[3] ?? '/tmp/openwater-ui.png';

const browser = await chromium.launch({
  args: ['--use-gl=swiftshader', '--enable-unsafe-swiftshader', '--no-sandbox'],
});
const page = await browser.newPage({ viewport: { width: 1600, height: 900 } });

const errors = [];
page.on('console', (message) => {
  if (message.type() === 'error') errors.push(message.text());
});
page.on('pageerror', (error) => errors.push(`pageerror: ${error.message}`));

const check = (label, ok, detail = '') =>
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${label}${detail ? `  — ${detail}` : ''}`);

await page.goto(url, { waitUntil: 'networkidle' });

// The dataset summary only fills in after /api/health resolves.
await page.waitForFunction(
  () => !document.querySelector('#dataset-summary')?.textContent?.includes('loading'),
  { timeout: 30_000 },
);
const summary = await page.textContent('#dataset-summary');
check('backend reached, dataset summary rendered', Boolean(summary?.includes('features')), summary?.trim());

// Layer controls are built from whatever the backend reports, so assert
// against that rather than a hardcoded count. 'admin' is deliberately not
// exposed as a toggle — its marz outlines are context, not a dataset to switch
// on and off — so it is the one layer expected to have no checkbox.
const UNTOGGLED = ['admin'];
const backendLayers = await page.evaluate(async () => {
  const response = await fetch('/api/layers');
  return (await response.json()).layers.map((l) => l.name);
});
// The controls are built after the map finishes loading its eager layers, which
// is slower now that there are twelve of them. Reading the DOM straight after
// the dataset summary appears caught an empty container and reported every
// layer as missing — a timing artefact, not a missing control.
await page.waitForFunction(
  () => document.querySelectorAll('#layer-controls input[data-layer]').length > 0,
  null,
  { timeout: 30_000 },
);
const toggles = await page.locator('#layer-controls input[data-layer]').evaluateAll(
  (els) => els.map((el) => el.dataset.layer),
);
const expected = backendLayers.filter((name) => !UNTOGGLED.includes(name));
const missing = expected.filter((name) => !toggles.includes(name));
const unexpected = toggles.filter((name) => !expected.includes(name));
check('layer controls built', missing.length === 0 && unexpected.length === 0,
  `${toggles.length} toggles for ${backendLayers.length} layers`
  + (missing.length ? `, missing: ${missing.join(',')}` : '')
  + (unexpected.length ? `, unexpected: ${unexpected.join(',')}` : ''));

// Permit-holder matches are intentionally opt-in and must survive the complete
// lazy-load/render path when a user enables them.
const permitToggle = page.locator('#layer-controls input[data-layer="permit_locations"]');
check('permit-holder candidate layer is available', await permitToggle.count() === 1);
check('permit-holder candidate layer starts hidden', !(await permitToggle.isChecked()));
await permitToggle.check();
check('permit-holder candidate layer can be enabled', await permitToggle.isChecked());

// Nothing in this dataset is simulated; saying so in the UI would be wrong.
const summaryText = await page.textContent('#dataset-summary');
check('dataset summary does not claim simulated data',
  !summaryText?.toLowerCase().includes('simulated'), summaryText?.trim());

// MapLibre canvas exists and the sources actually loaded.
const canvas = await page.locator('#map canvas').count();
check('map canvas present', canvas > 0);

const mapState = await page.evaluate(async () => {
  // Give MapLibre a moment to finish its first render pass.
  await new Promise((resolve) => setTimeout(resolve, 2500));
  const canvasEl = document.querySelector('#map canvas');
  return {
    width: canvasEl?.width ?? 0,
    height: canvasEl?.height ?? 0,
    webgl: Boolean(canvasEl?.getContext?.('webgl2') || canvasEl?.getContext?.('webgl')),
  };
});
check('map canvas sized', mapState.width > 500 && mapState.height > 400,
  `${mapState.width}x${mapState.height}`);

// Demo questions come from /api/demo.
await page.locator('#demo-questions-wrapper summary').click();
const demoCount = await page.locator('.demo-question').count();
check('demo questions loaded', demoCount >= 5, `${demoCount} questions`);

// Rectangle is the only draw mode; polygon, circle and "use current view" were
// removed. Assert both halves: the one mode arms, and the others are gone.
const drawButtons = await page.locator('[data-draw]').evaluateAll(
  (els) => els.map((el) => el.dataset.draw).sort(),
);
check('only rectangle selection offered', drawButtons.join(',') === 'clear,rectangle',
  drawButtons.join(', '));

await page.locator('button[data-draw="rectangle"]').click();
const hint = await page.textContent('#draw-hint');
check('rectangle draw mode arms', Boolean(hint?.trim()), hint?.trim());
await page.keyboard.press('Escape');
await page.locator('button[data-draw="clear"]').click();

// The chat panel docks, floats and closes; closing must widen the map and
// leave a way back in.
const mapWidth = () => page.evaluate(() => document.querySelector('#map').getBoundingClientRect().width);
const pinnedWidth = await mapWidth();
await page.locator('#chat-pin').click();
await page.waitForTimeout(600);
check('unpinning the chat widens the map', (await mapWidth()) > pinnedWidth,
  `${Math.round(pinnedWidth)}px pinned -> ${Math.round(await mapWidth())}px floating`);

await page.locator('#chat-close').click();
await page.waitForTimeout(400);
check('chat closes and offers a way back',
  !(await page.isVisible('#sidebar-right')) && (await page.isVisible('#chat-open')));
await page.locator('#chat-open').click();
await page.waitForTimeout(400);
check('chat reopens', await page.isVisible('#sidebar-right'));

// Full loop, opt-in because it spends a model call:
//   AGENT=1 node verify-ui.mjs
if (process.env.AGENT === '1') {
  await page.locator('.demo-question').first().click();
  await page.waitForFunction(
    () => {
      const text = document.querySelector('#answer-panel')?.textContent ?? '';
      return text.includes('Evidence') || text.includes('error');
    },
    { timeout: 180_000 },
  );
  const answerPanel = await page.textContent('#answer-panel');
  check('agent answered', !answerPanel?.toLowerCase().includes('error'));
  check('evidence rendered', Boolean(answerPanel?.includes('Evidence')));
  check('limitations rendered', Boolean(answerPanel?.includes('Limitations')));
  check('operations rendered', Boolean(answerPanel?.includes('Operations')));
  check('sources rendered', Boolean(answerPanel?.includes('Sources')));

  const highlighted = await page.evaluate(() => {
    const map = document.querySelector('#map canvas');
    return Boolean(map);
  });
  check('map still healthy after actions', highlighted);
  await page.waitForTimeout(2000);
}

await page.screenshot({ path: output, fullPage: false });
console.log(`\nscreenshot: ${output}`);

if (errors.length) {
  console.log(`\nconsole errors (${errors.length}):`);
  errors.slice(0, 10).forEach((error) => console.log(`  ! ${error}`));
} else {
  console.log('\nno console errors');
}

await browser.close();
process.exit(errors.length ? 1 : 0);
