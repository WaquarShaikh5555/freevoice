'use client';

import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { useEffect, useState } from 'react';
import { apiRequest, type Health } from '@/lib/api';

const links = [
  { href: '/', label: 'Studio' },
  { href: '/clone', label: 'Voice Cloning' },
  { href: '/tts', label: 'Text to Speech' },
  { href: '/about', label: 'About' },
];

export function Nav() {
  const pathname = usePathname();
  const [open, setOpen] = useState(false);
  const [health, setHealth] = useState<Health | null>(null);
  const [online, setOnline] = useState<boolean | null>(null);

  useEffect(() => {
    let active = true;
    const check = async () => {
      try {
        const result = await apiRequest<Health>('/health');
        if (active) { setHealth(result); setOnline(true); }
      } catch {
        if (active) { setHealth(null); setOnline(false); }
      }
    };
    check();
    const timer = window.setInterval(check, 30000);
    return () => { active = false; window.clearInterval(timer); };
  }, []);

  useEffect(() => setOpen(false), [pathname]);

  return (
    <header className="sticky top-0 z-50 border-b border-line bg-[#0b0c0e]/95 backdrop-blur-sm">
      <div className="mx-auto flex h-[73px] max-w-[1440px] items-center justify-between gap-4 px-4 sm:px-6 lg:px-10">
        <Link href="/" className="flex shrink-0 items-center gap-3" aria-label="FreeVoice home — Made By Waquar, An Eternalz Project">
          <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-accent text-[#11130d]">
            <svg width="21" height="21" viewBox="0 0 24 24" fill="none" aria-hidden="true">
              <path d="M4 10v4M8 7v10M12 4v16M16 8v8M20 10v4" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
            </svg>
          </span>
          <span className="flex flex-col">
            <span className="text-lg font-semibold tracking-[-0.03em]">FreeVoice</span>
            <span className="max-w-[170px] text-[9px] leading-3 text-muted sm:max-w-none sm:text-[10px] sm:leading-4">Made By Waquar, An Eternalz Project</span>
          </span>
          <span className="hidden rounded-md border border-line px-2 py-1 text-[10px] font-medium uppercase tracking-wider text-muted sm:inline">open studio</span>
        </Link>
        <div className="flex items-center gap-3">
          <div className="hidden items-center gap-2 text-xs text-muted md:flex" title={health?.model_error || 'Backend health'}>
            <span className={`h-2 w-2 rounded-full ${online === null ? 'bg-[#687079]' : online ? (health?.model_ready ? 'bg-accent' : health?.model_state === 'failed' ? 'bg-red-400' : 'bg-amber-400') : 'bg-red-400'}`} />
            {online === null ? 'Checking backend…' : online ? (health?.model_ready ? 'Model ready' : health?.model_state === 'failed' ? 'Model unavailable' : 'Model loading') : 'Backend unavailable'}
          </div>
          <button
            type="button"
            className="btn-secondary !px-3 md:hidden"
            aria-label="Toggle navigation"
            aria-expanded={open}
            onClick={() => setOpen((value) => !value)}
          >
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" aria-hidden="true">
              {open ? <path d="M6 6l12 12M18 6L6 18" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" /> : <path d="M4 7h16M4 12h16M4 17h16" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />}
            </svg>
          </button>
        </div>
      </div>
      <nav className={`${open ? 'flex' : 'hidden'} border-t border-line px-4 py-3 md:flex md:border-0 md:px-6 md:py-0 lg:px-10`} aria-label="Main navigation">
        <div className="flex w-full flex-col gap-1 md:flex-row md:items-center md:gap-2">
          {links.map((link) => {
            const active = pathname === link.href;
            return (
              <Link
                key={link.href}
                href={link.href}
                className={`rounded-lg px-3 py-2 text-sm transition md:py-2 ${active ? 'bg-[#1d2216] text-accent' : 'text-[#aab1b8] hover:bg-[#15181b] hover:text-white'}`}
              >
                {link.label}
              </Link>
            );
          })}
          <span className="ml-auto hidden text-[11px] text-[#687079] lg:block">No paid APIs · CPU inference</span>
        </div>
      </nav>
    </header>
  );
}
