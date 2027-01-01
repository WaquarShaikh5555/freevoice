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
  // Chromium does not expose multipart bodies on every request event. Capture
  // the same request through Playwright's route API, then continue it unchanged
  // so this remains a real public submission rather than a mocked conversion.
  await page.route('**/api/moss/generate/clone', async (route) => {
    const request = route.request();
    if (request.method() === 'POST') {
      const body = request.postDataBuffer();
      const text = request.postData();
      upload = {
        url: request.url(),
        bytes: body ? body.length : text ? Buffer.byteLength(text) : null,
        hasMp3Name: body
          ? body.includes(Buffer.from('freevoice-large-reference.mp3'))
          : Boolean(text && text.includes('freevoice-large-reference.mp3')),
        hasWavName: body
          ? body.includes(Buffer.from('freevoice-large-reference.wav'))
          : Boolean(text && text.includes('freevoice-large-reference.wav')),
        contentType: request.headers()['content-type'] || null,
        contentLength: request.headers()['content-length'] || null,
      };
    }
    await route.continue();
  });
  page.on('response', (response) => {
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
    const cloneResponsePromise = page.waitForResponse((response) =>
      response.url().includes('/api/moss/generate/clone') && response.request().method() === 'POST',
    { timeout: 60000 });
    await generate.click();
    const cloneResponse = await cloneResponsePromise;
    const cloneBody = await cloneResponse.text();
    cloneResponses.push({ status: cloneResponse.status(), body: cloneBody });
    console.log('LARGE_UPLOAD_CLONE_RESPONSE ' + JSON.stringify(cloneResponses.at(-1)));
    if (cloneResponse.status() === 413) throw new Error('The clone request still returned 413');
    if (!cloneResponse.ok()) throw new Error(`Clone submission failed: ${cloneResponse.status()} ${cloneBody}`);
    let created;
    try {
      created = JSON.parse(cloneBody);
    } catch {
      throw new Error(`Clone submission returned non-JSON: ${cloneBody}`);
    }
    if (!created.job_id) throw new Error(`Clone response has no job ID: ${cloneBody}`);
    if (created.status === 'failed') throw new Error(`Clone job failed immediately: ${cloneBody}`);

    // Poll the durable job directly so a failed/expired job is reported now,
    // rather than waiting ten minutes for an audio element that will never appear.
    const deadline = Date.now() + 600000;
    let job = null;
    while (Date.now() < deadline) {
      const response = await page.evaluate(async (id) => {
        const result = await fetch(`/api/moss/jobs/${id}`, { cache: 'no-store' });
        return { status: result.status, body: await result.json() };
      }, created.job_id);
      jobResponses.push({ url: `/api/moss/jobs/${created.job_id}`, status: response.status });
      if (response.status === 200 && (response.body.status === 'completed' || response.body.status === 'failed')) {
        job = response;
        break;
      }
      if (response.status === 404) throw new Error(`Durable job disappeared: ${JSON.stringify(response)}`);
      await page.waitForTimeout(1200);
    }
    if (!job) throw new Error(`Timed out waiting for durable job ${created.job_id}`);
    console.log('LARGE_UPLOAD_JOB_RESULT ' + JSON.stringify(job));
    if (job.status !== 200 || job.body.status !== 'completed') {
      throw new Error(`Job did not complete: ${JSON.stringify(job)}`);
    }

    await page.waitForFunction(() => Array.from(document.querySelectorAll('audio')).some((audio) =>
      audio.src.includes('/api/moss/audio/') && audio.readyState >= 2 && audio.duration > 0 && !audio.error,
    ), null, { timeout: 60000 });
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
    const jobId = created.job_id;
    if (!audioInfo.src.includes(`/api/moss/audio/${jobId}`)) {
      throw new Error(`Generated audio does not belong to job ${jobId}: ${audioInfo.src}`);
    }

    const downloadPromise = page.waitForEvent('download', { timeout: 30000 });
    await page.getByRole('link', { name: /Download WAV/ }).click();
    const download = await downloadPromise;
    const downloadPath = await download.path();
    const wav = fs.readFileSync(downloadPath);
    if (wav.toString('ascii', 0, 4) !== 'RIFF' || wav.toString('ascii', 8, 12) !== 'WAVE') throw new Error('Downloaded file is not a WAV');
    if (!upload || upload.bytes === null || upload.bytes >= fs.statSync(source).size || upload.bytes > 4718592 || !upload.hasMp3Name || upload.hasWavName) {
      throw new Error(`Unexpected clone upload: ${JSON.stringify(upload)}`);
    }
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
  try {
    fs.writeFileSync('/tmp/freevoice-browser-error.txt', error.stack || String(error));
  } catch {
    // The console remains the primary diagnostic if /tmp is unavailable.
  }
  process.exitCode = 1;
});
