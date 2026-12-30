import type { Metadata } from 'next';
import { Studio } from '@/components/Studio';

export const metadata: Metadata = { title: 'Voice Cloning' };

export default function ClonePage() {
  return <Studio key="clone" mode="clone" />;
}
