import type { Metadata } from 'next';
import Link from 'next/link';

export const metadata: Metadata = { title: 'About' };

const languages = [
  ['zh', 'Chinese'], ['en', 'English'], ['de', 'German'], ['es', 'Spanish'], ['fr', 'French'],
  ['ja', 'Japanese'], ['it', 'Italian'], ['he', 'Hebrew'], ['hu', 'Hungarian'], ['ko', 'Korean'], ['ru', 'Russian'],
  ['fa', 'Persian (Farsi)'], ['ar', 'Arabic'], ['pl', 'Polish'], ['pt', 'Portuguese'], ['cs', 'Czech'],
  ['da', 'Danish'], ['sv', 'Swedish'], ['el', 'Greek'], ['tr', 'Turkish'],
];

export default function AboutPage() {
  return (
    <div className="mx-auto max-w-4xl">
      <p className="eyebrow mb-3">About FreeVoice</p>
      <h1 className="text-4xl font-semibold tracking-[-0.055em] sm:text-5xl">Open audio tools.<br />No paid inference.</h1>
      <p className="mt-5 max-w-2xl text-base leading-7 text-muted">FreeVoice connects a dark, focused browser studio to a real MOSS-TTS-Nano ONNX CPU backend. It is an open-source project, not a hosted synthetic-voice API with usage credits.</p>

      <div className="mt-10 grid gap-5 sm:grid-cols-2">
        <section className="panel p-6">
          <h2 className="text-lg font-semibold">What runs where</h2>
          <p className="mt-3 text-sm leading-6 text-muted">The Next.js frontend is static and deployable to Cloudflare Pages. The FastAPI service loads the official ONNX graphs once and serves one queued inference worker. Generated audio is returned as WAV.</p>
        </section>
        <section className="panel p-6">
          <h2 className="text-lg font-semibold">Real inference, not an imitation</h2>
          <p className="mt-3 text-sm leading-6 text-muted">The backend vendors the official OpenMOSS ONNX runtime and downloads its official weights. There is no hardcoded speech, mock generator, or substitute paid service.</p>
        </section>
      </div>

      <section className="panel mt-6 p-6 sm:p-8">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div><p className="eyebrow">Language coverage</p><h2 className="mt-2 text-xl font-semibold">Only documented model languages</h2></div>
          <span className="text-xs text-muted">{languages.length} codes listed by upstream</span>
        </div>
        <div className="mt-6 grid grid-cols-2 gap-x-5 gap-y-3 sm:grid-cols-3">
          {languages.map(([code, name]) => <div key={code} className="flex items-center justify-between border-b border-line pb-2 text-sm"><span className="text-[#c5cbd0]">{name}</span><span className="font-mono text-xs text-accent">{code}</span></div>)}
        </div>
        <p className="mt-5 text-xs leading-5 text-muted">The upstream README table lists 19 codes and omits Hebrew. The Hugging Face model card’s language metadata lists 20, including Hebrew (`he`) and Hungarian (`hu`); FreeVoice uses that verified metadata. Hindi is not listed and is not supported. MOSS detects language from text; the selector is validated against this list.</p>
      </section>

      <section className="mt-6 grid gap-5 sm:grid-cols-2">
        <section className="panel p-6">
          <h2 className="text-lg font-semibold">Deployment limitations</h2>
          <ul className="mt-3 space-y-2 text-sm leading-6 text-muted">
            <li>· CPU inference can be slow for long text.</li>
            <li>· One worker and a bounded queue protect the backend.</li>
            <li>· The backend must stay running on an always-on CPU machine or VM.</li>
            <li>· Cloudflare Pages supplies the frontend URL and custom-domain records; this project does not invent DNS values.</li>
          </ul>
        </section>
        <section className="panel p-6">
          <h2 className="text-lg font-semibold">Privacy & consent</h2>
          <p className="mt-3 text-sm leading-6 text-muted">Reference recordings are kept only in temporary storage and deleted after inference or expiry. Generated audio also expires. Cloning requires an explicit ownership/permission checkbox; that checkbox is not proof of identity. Only clone voices you own or are authorized to use.</p>
        </section>
      </section>

      <div className="mt-10 flex flex-wrap gap-3">
        <Link href="/tts" className="btn-primary">Open the studio</Link>
        <a href="https://github.com/OpenMOSS/MOSS-TTS-Nano" target="_blank" rel="noreferrer" className="btn-secondary">MOSS-TTS-Nano on GitHub</a>
      </div>
      <p className="mt-8 text-xs leading-5 text-muted">Model code: Apache-2.0. Model-weight and dependency licenses are tracked separately in <span className="font-mono text-[#c5cbd0]">docs/MODEL_LICENSES.md</span>.</p>
    </div>
  );
}
