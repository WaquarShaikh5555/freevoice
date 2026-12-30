import type { Metadata } from 'next';
import { Studio } from '@/components/Studio';

export const metadata: Metadata = { title: 'Text to Speech' };

export default function TtsPage() {
  return <Studio key="tts" mode="tts" />;
}
