const fs = require('fs');
const { chromium } = require('/tmp/freevoice-browser/node_modules/playwright');

(async () => {
  const source = process.env.REFERENCE_PATH || '/tmp/freevoice-large-reference.wav';
  if (fs.statSync(source).size <= 4.5 * 1024 * 1024) throw new Error('Reference must exceed the 4.5 MiB request ceiling');
  const launchOptions = {
    headless: true,
    args: ['--no-sandbox', '--disable-dev-shm-usage', '--autoplay-policy=no-user-gesture-required'],
  };
  if (process.env.CHROMIUM_PATH) launchOptions.executablePath = process.env.CHROMIUM_PATH;
  const browser = await chromium.launch(launchOptions);
  const context = await browser.newContext({ acceptDownloads: true });
  const page = await context.newPage();
  const pageErrors = [];
  const consoleErrors = [];
  const cloneResponses = [];
  const jobResponses = [];
  let upload = null;
  page.on('pageerror', (error) => pageErrors.push(error.message));
  page.on('console', (message) => {
    if (message.type() === 'error') consoleErrors.push(message.text());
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
    if (response.url().includes('/api/moss/jobs/')) jobResponses.push({ url: response.url(), status: response.status() });
  });

  try {
    await page.goto(`https://voice.eternalz.me/clone/?large-upload-check=${Date.now()}`, { waitUntil: 'networkidle', timeout: 60000 });
    await page.locator('input[type="file"]').setInputFiles(source);
    await page.getByText('freevoice-large-reference.mp3', { exact: true }).waitFor({ timeout: 120000 });
    const preview = await page.evaluate(() => {
      const audio = Array.from(document.querySelectorAll('audio')).find((item) => item.src.startsWith('blob:'));
      return audio ? { src: audio.src, duration: audio.duration, readyState: audio.readyState, error: audio.error?.message || null } : null;
    });
    if (!preview) throw new Error('Original-file preview was not retained');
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
      audio.src.includes('/api/moss/audio/') && audio.readyState >= 2 && audio.duration > 0 && !audio.error,
    ), null, { timeout: 600000 });
    const audioInfo = await page.evaluate(() => {
      const element = Array.from(document.querySelectorAll('audio')).find((item) => item.src.includes('/api/moss/audio/') && item.duration > 0);
      if (!element) throw new Error('No generated audio element');
      return { src: element.src, duration: element.duration, readyState: element.readyState, error: element.error ? element.error.message : null };
    });
    const playResult = await page.evaluate(async () => {
      const element = Array.from(document.querySelectorAll('audio')).find((item) => item.src.includes('/api/moss/audio/') && item.duration > 0);
      try {
        await element.play();
        return 'play() resolved';
      } catch (error) {
        return `play() rejected: ${error.message}`;
      }
    });
    if (playResult !== 'play() resolved') throw new Error(playResult);
    await page.waitForFunction(() => {
      const element = Array.from(document.querySelectorAll('audio')).find((item) => item.src.includes('/api/moss/audio/') && item.duration > 0);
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
    if (!upload || upload.bytes === null || upload.bytes >= fs.statSync(source).size || upload.bytes > 4718592 || !upload.hasMp3Name || upload.hasWavName) {
      throw new Error(`Unexpected clone upload: ${JSON.stringify(upload)}`);
    }
    if (cloneResponses.includes(413)) throw new Error('The clone request still returned 413');
    if (pageErrors.length) throw new Error(`Browser errors: ${pageErrors.join(' | ')}`);
    const result = {
      job_id: jobId,
      job_status: job.body.status,
      source_bytes: fs.statSync(source).size,
      upload,
      clone_responses: cloneResponses,
      job_responses: jobResponses,
      audio_src: audioInfo.src,
      duration_seconds: audioInfo.duration,
      ready_state: audioInfo.readyState,
      played: true,
      play_result: playResult,
      preview,
      download_bytes: wav.length,
      download_name: download.suggestedFilename(),
      page_errors: pageErrors,
      console_errors: consoleErrors,
    };
    fs.writeFileSync('/tmp/freevoice-large-upload-result.json', JSON.stringify(result, null, 2));
    console.log('LARGE_UPLOAD_BROWSER_RESULT ' + JSON.stringify(result));
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error('LARGE_UPLOAD_BROWSER_FAILED ' + error.stack);
  process.exitCode = 1;
});
