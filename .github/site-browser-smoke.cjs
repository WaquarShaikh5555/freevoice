const fs = require('fs');
const { chromium } = require('/tmp/freevoice-browser/node_modules/playwright');

(async () => {
  const browser = await chromium.launch({
    headless: true,
    args: ['--no-sandbox', '--autoplay-policy=no-user-gesture-required'],
  });
  const context = await browser.newContext({ acceptDownloads: true });
  const page = await context.newPage();
  const requests = [];
  const errors = [];
  page.on('request', (request) => {
    if (request.url().includes('/api/moss')) requests.push(request.url());
  });
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('console', (message) => {
    if (message.type() === 'error') errors.push(message.text());
  });

  try {
    await page.goto('https://voice.eternalz.me/clone/', { waitUntil: 'networkidle', timeout: 60000 });
    await page.locator('input[type="file"]').setInputFiles(process.env.REFERENCE_PATH);
    await page.locator('#reference-transcript').fill('This is a FreeVoice voice cloning test.');
    await page.locator('input[type="checkbox"]').check();
    await page.locator('textarea[placeholder="Enter the new words for this voice…"]').fill('This is a FreeVoice voice cloning test.');
    await page.waitForFunction(() => {
      const select = document.querySelector('#language');
      return select && Array.from(select.options).some((option) => option.value === 'en');
    }, null, { timeout: 60000 });
    await page.selectOption('#language', 'en');
    const generate = page.getByRole('button', { name: /Clone voice & generate/ });
    await page.waitForFunction(() => {
      const button = Array.from(document.querySelectorAll('button')).find((item) => item.textContent.includes('Clone voice & generate'));
      return button && !button.disabled;
    }, null, { timeout: 90000 });
    await generate.click();

    await page.waitForFunction(() => {
      return Array.from(document.querySelectorAll('audio')).some((audio) =>
        audio.src.includes('/api/moss/audio/') && audio.readyState >= 2 && audio.duration > 0 && !audio.error,
      );
    }, null, { timeout: 180000 });
    const audioInfo = await page.evaluate(() => {
      const element = Array.from(document.querySelectorAll('audio')).find((item) => item.src.includes('/api/moss/audio/'));
      if (!element) throw new Error('No generated audio element');
      return { src: element.src, duration: element.duration, readyState: element.readyState, error: element.error ? element.error.message : null };
    });
    await page.evaluate(async () => {
      const element = Array.from(document.querySelectorAll('audio')).find((item) => item.src.includes('/api/moss/audio/'));
      await element.play();
    });
    await page.waitForFunction(() => {
      const element = Array.from(document.querySelectorAll('audio')).find((item) => item.src.includes('/api/moss/audio/'));
      return element && element.currentTime > 0 && !element.error;
    }, null, { timeout: 30000 });
    const played = await audioInfo.src.match(/\/api\/moss\/audio\/([a-f0-9]+)/);
    if (!played) throw new Error('Generated audio URL did not use the same-origin MOSS route');

    const downloadPromise = page.waitForEvent('download', { timeout: 30000 });
    await page.getByRole('link', { name: /Download WAV/ }).click();
    const download = await downloadPromise;
    const downloadPath = await download.path();
    const wav = fs.readFileSync(downloadPath);
    if (wav.toString('ascii', 0, 4) !== 'RIFF' || wav.toString('ascii', 8, 12) !== 'WAVE') {
      throw new Error('Downloaded file is not a WAV');
    }
    const result = {
      job_id: played[1],
      audio_src: audioInfo.src,
      duration_seconds: audioInfo.duration,
      ready_state: audioInfo.readyState,
      played: true,
      download_bytes: wav.length,
      download_name: download.suggestedFilename(),
      moss_requests: requests,
      page_errors: errors,
    };
    console.log('::notice::BROWSER_RESULT ' + JSON.stringify(result));
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error('::error::BROWSER_SMOKE_FAILED ' + error.stack);
  process.exitCode = 1;
});
