// Browser-side conversion keeps uploads in a format libsndfile can read on the
// backend. It does not generate or replace any speech audio. Large PCM files
// are converted to MP3 so Vercel's request-body limit does not reject them
// before FastAPI can validate the reference recording.
export async function blobToMp3(blob: Blob, filename = 'reference.mp3'): Promise<File> {
  const AudioContextClass = window.AudioContext || (window as typeof window & { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
  if (!AudioContextClass) throw new Error('This browser cannot prepare audio files.');
  const context = new AudioContextClass();
  try {
    const input = await blob.arrayBuffer();
    const decoded = await context.decodeAudioData(input);
    const channels = Math.min(2, decoded.numberOfChannels) as 1 | 2;
    const { Mp3Encoder } = await import('@_mehrad/lamejs');
    const encoder = new Mp3Encoder(channels, decoded.sampleRate, 128);
    const channelData = Array.from({ length: channels }, (_, channel) =>
      floatTo16BitPcm(decoded.getChannelData(channel)),
    );
    const chunks: ArrayBuffer[] = [];
    const blockSize = 1152;
    for (let offset = 0; offset < decoded.length; offset += blockSize) {
      const left = channelData[0].subarray(offset, offset + blockSize);
      const right = channels === 2 ? channelData[1].subarray(offset, offset + blockSize) : undefined;
      const encoded = encoder.encodeBuffer(left, right);
      if (encoded.length) chunks.push(new Uint8Array(encoded).buffer);
      // Keep long recordings responsive and avoid retaining encoder internals
      // in a single large synchronous loop.
      if (offset % (blockSize * 100) === 0) await new Promise<void>((resolve) => setTimeout(resolve, 0));
    }
    const finalChunk = encoder.flush();
    if (finalChunk.length) chunks.push(new Uint8Array(finalChunk).buffer);
    return new File(chunks, filename, { type: 'audio/mpeg' });
  } finally {
    await context.close().catch(() => undefined);
  }
}

function floatTo16BitPcm(samples: Float32Array): Int16Array {
  const pcm = new Int16Array(samples.length);
  for (let index = 0; index < samples.length; index += 1) {
    const sample = Math.max(-1, Math.min(1, samples[index]));
    pcm[index] = sample < 0 ? sample * 0x8000 : sample * 0x7fff;
  }
  return pcm;
}

// Kept for callers that need a lossless WAV preview or local conversion.
export async function blobToWav(blob: Blob): Promise<Blob> {
  const AudioContextClass = window.AudioContext || (window as typeof window & { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
  if (!AudioContextClass) throw new Error('This browser cannot prepare microphone audio.');
  const context = new AudioContextClass();
  try {
    const input = await blob.arrayBuffer();
    const decoded = await context.decodeAudioData(input);
    const channels = Math.min(2, decoded.numberOfChannels);
    const frames = decoded.length;
    const bytesPerSample = 2;
    const buffer = new ArrayBuffer(44 + frames * channels * bytesPerSample);
    const view = new DataView(buffer);
    writeAscii(view, 0, 'RIFF');
    view.setUint32(4, 36 + frames * channels * bytesPerSample, true);
    writeAscii(view, 8, 'WAVE');
    writeAscii(view, 12, 'fmt ');
    view.setUint32(16, 16, true);
    view.setUint16(20, 1, true);
    view.setUint16(22, channels, true);
    view.setUint32(24, decoded.sampleRate, true);
    view.setUint32(28, decoded.sampleRate * channels * bytesPerSample, true);
    view.setUint16(32, channels * bytesPerSample, true);
    view.setUint16(34, 16, true);
    writeAscii(view, 36, 'data');
    view.setUint32(40, frames * channels * bytesPerSample, true);
    const channelData = Array.from({ length: channels }, (_, channel) => decoded.getChannelData(channel));
    let offset = 44;
    for (let frame = 0; frame < frames; frame += 1) {
      for (let channel = 0; channel < channels; channel += 1) {
        const sample = Math.max(-1, Math.min(1, channelData[channel][frame]));
        view.setInt16(offset, sample < 0 ? sample * 0x8000 : sample * 0x7fff, true);
        offset += 2;
      }
    }
    return new Blob([buffer], { type: 'audio/wav' });
  } finally {
    await context.close().catch(() => undefined);
  }
}

function writeAscii(view: DataView, offset: number, value: string): void {
  for (let index = 0; index < value.length; index += 1) view.setUint8(offset + index, value.charCodeAt(index));
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function formatDuration(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds <= 0) return '0:00';
  if (seconds < 10) {
    const whole = Math.floor(seconds);
    const tenths = Math.floor((seconds - whole) * 10);
    return `0:${String(whole).padStart(2, '0')}.${tenths}`;
  }
  const whole = Math.max(0, Math.round(seconds));
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, '0')}`;
}
