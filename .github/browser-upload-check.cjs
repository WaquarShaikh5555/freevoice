const fs = require('fs');
const { chromium } = require('/tmp/freevoice-browser/node_modules/playwright');

(async () => {
  const browser = await chromium.launch({
    headless: true,
    args: ['--no-sandbox', '--autoplay-policy=no-user-gesture-required'],
  });
  const context = await browser.newContext({ acceptDownloads: true });
  const page = await context.newPage();
  const pageErrors = [];
  const cloneResponses = [];
  let upload = null;
  page.on('pageerror', (error) => pageErrors.push(error.message));
  page.on('console', (message) => {
    if (message.type() === 'error') pageErrors.push(message.text());
  });
  page.on('request', (request) => {
    if (!request.url().includes('/api/moss/generate/clone')) return;
    const body = request.postDataBuffer();
    upload = {
      url: request.url(),
      bytes: body ? body.length : null,
      hasMp3Name: body ? body.includes(Buffer.from('freevoice-large-reference.mp3')) : false,
      hasWavName: body ? body.includes(Buffer.from('freevoice-large-reference.wav')) : false,
    };
  });
  page.on('response', (response) => {
    if (response.url().includes('/api/moss/generate/clone')) cloneResponses.push(response.status());
  });

  try {
    await page.goto('https://voice.eternalz.me/clone/?large-upload-check=1', { waitUntil: 'networkidle', timeout: 60000 });
    await page.locator('input[type="file"]').setInputFiles(process.env.REFERENCE_PATH);
    await page.getByText('freevoice-large-reference.mp3', { exact: true }).waitFor({ timeout: 120000 });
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

    await page.waitForFunction(() => Array.from(document.querySelectorAll('audio')).some((audio) =>
      audio.src.includes('/api/moss/') && audio.readyState >= 2 && audio.duration > 0 && !audio.error,
    ), null, { timeout: 240000 });
    const audioInfo = await page.evaluate(() => {
      const element = Array.from(document.querySelectorAll('audio')).find((item) => item.src.includes('/api/moss/') && item.duration > 0);
      if (!element) throw new Error('No generated audio element');
      return { src: element.src, duration: element.duration, readyState: element.readyState, error: element.error ? element.error.message : null };
    });
    await page.evaluate(async () => {
      const element = Array.from(document.querySelectorAll('audio')).find((item) => item.src.includes('/api/moss/') && item.duration > 0);
      await element.play();
    });
    await page.waitForFunction(() => {
      const element = Array.from(document.querySelectorAll('audio')).find((item) => item.src.includes('/api/moss/') && item.duration > 0);
      return element && element.currentTime > 0 && !element.error;
    }, null, { timeout: 30000 });
    const jobId = audioInfo.src.match(/([a-f0-9]{32})/)?.[1];
    if (!jobId) throw new Error('Could not identify the generated job');
    const job = await page.evaluate(async (id) => {
      const response = await fetch(`/api/moss/jobs/${id}`, { cache: 'no-store' });
      return { status: response.status, body: await response.json() };
    }, jobId);
    if (job.status !== 200 || job.body.status !== 'completed') throw new Error(`Job did not complete: ${JSON.stringify(job)}`);

    const downloadPromise = page.waitForEvent('download', { timeout: 30000 });
    await page.getByRole('link', { name: /Download WAV/ }).click();
    const download = await downloadPromise;
    const downloadPath = await download.path();
    const wav = fs.readFileSync(downloadPath);
    if (wav.toString('ascii', 0, 4) !== 'RIFF' || wav.toString('ascii', 8, 12) !== 'WAVE') throw new Error('Downloaded file is not a WAV');
    if (!upload || upload.bytes === null || upload.bytes > 4718592 || !upload.hasMp3Name || upload.hasWavName) {
      throw new Error(`Unexpected clone upload: ${JSON.stringify(upload)}`);
    }
    if (cloneResponses.includes(413)) throw new Error('The clone request still returned 413');
    if (pageErrors.length) throw new Error(`Browser errors: ${pageErrors.join(' | ')}`);
    console.log('::notice::LARGE_UPLOAD_BROWSER_RESULT ' + JSON.stringify({
      job_id: jobId,
      job_status: job.body.status,
      upload,
      clone_responses: cloneResponses,
      audio_src: audioInfo.src,
      duration_seconds: audioInfo.duration,
      ready_state: audioInfo.readyState,
      played: true,
      download_bytes: wav.length,
      download_name: download.suggestedFilename(),
      page_errors: pageErrors,
    }));
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error('::error::LARGE_UPLOAD_BROWSER_FAILED ' + error.stack);
  process.exitCode = 1;
});
