/**
 * What the Talk screen shows, worked out from the messages alone. No React
 * and no native code, so it can be tested (`tests/talk.test.cjs`).
 */

import type { AskSource } from '@/api/types';

export interface Line {
  id: number;
  who: 'you' | 'audaxity';
  text: string;
}

export type Phase = 'idle' | 'connecting' | 'listening' | 'looking' | 'ended';

export interface Talk {
  phase: Phase;
  lines: Line[];
  sources: AskSource[];
  /** A reminder was put in Approvals during this talk. */
  proposed: boolean;
  /** Why it ended, when that needs saying. */
  note: string | null;
  /** The next words start a new bubble. */
  fresh: boolean;
}

export type Message =
  | { type: 'start' }
  | { type: 'ready' }
  | { type: 'transcript'; role: 'you' | 'audaxity'; text: string }
  | { type: 'working'; tool: string }
  | { type: 'sources'; sources: AskSource[] }
  | { type: 'interrupted' }
  | { type: 'turn_complete' }
  | { type: 'ended'; reason: string }
  | { type: 'closed'; why: string; detail?: string };

export const EMPTY: Talk = {
  phase: 'idle', lines: [], sources: [], proposed: false, note: null, fresh: true,
};

const ENDINGS: Record<string, string> = {
  quiet: 'Ended after a minute and a half of quiet.',
  time_limit: 'That was ten minutes, the limit for one talk. Start another any time.',
  model_closed: 'The voice service ended the talk. Start again to continue.',
  unreachable: 'Could not reach your server. Check that it is on, then try again.',
  bad_address: 'The server address in Settings is not valid.',
  microphone: 'The microphone is busy in another app.',
  speaker: 'The speaker could not be opened.',
  interrupted: 'Ended because a call or another app took the sound.',
  background: 'Ended because you left the app.',
};

export function step(talk: Talk, message: Message): Talk {
  switch (message.type) {
    case 'start':
      return { ...EMPTY, phase: 'connecting' };
    case 'ready':
      return { ...talk, phase: 'listening' };
    case 'transcript': {
      const last = talk.lines[talk.lines.length - 1];
      // Text arrives a few words at a time; the same speaker carries on.
      if (last && last.who === message.role && !talk.fresh) {
        const lines = talk.lines.slice(0, -1);
        lines.push({ ...last, text: last.text + message.text });
        return { ...talk, phase: 'listening', lines };
      }
      const text = message.text.trimStart();
      if (!text) return talk;
      return {
        ...talk,
        phase: 'listening',
        fresh: false,
        lines: [...talk.lines, { id: talk.lines.length, who: message.role, text }],
        // A new question: the last answer's sources are not its sources.
        sources: message.role === 'you' ? [] : talk.sources,
      };
    }
    case 'working':
      return {
        ...talk,
        phase: 'looking',
        proposed: talk.proposed || message.tool === 'propose_reminder',
      };
    case 'sources': {
      const seen = new Set(talk.sources.map((s) => `${s.kind}:${s.id}`));
      const added = message.sources.filter((s) => !seen.has(`${s.kind}:${s.id}`));
      return { ...talk, sources: [...talk.sources, ...added] };
    }
    case 'interrupted':
    case 'turn_complete':
      return { ...talk, phase: 'listening', fresh: true };
    case 'ended':
      return { ...talk, phase: 'ended', note: ENDINGS[message.reason] ?? talk.note };
    case 'closed':
      return {
        ...talk,
        phase: 'ended',
        note: talk.note ?? (message.detail || ENDINGS[message.why]) ?? null,
      };
    default:
      return talk;
  }
}

/** http://host/x -> ws://host/x/v1/live */
export function liveAddress(baseUrl: string): string {
  return `${baseUrl.replace(/\/+$/, '').replace(/^http/i, 'ws')}/v1/live`;
}
