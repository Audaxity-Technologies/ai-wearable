/**
 * Setting what was approved out loud.
 *
 * Done after the talk, not during it: setting an alarm brings the clock app
 * to the front, and that ends the talk. If the phone dies first, or the app
 * is closed, the server still has it waiting, and it is set the next time
 * the app is opened.
 *
 * Each one is taken from the server first (`claim`), which only one phone
 * can do once, so nothing is set twice. One that was taken and never
 * reported back is not retried by guesswork: the user is asked.
 */

import { AppState, Platform } from 'react-native';
import { create } from 'zustand';

import type { AudaxityApi } from '@/api/client';
import type { ActionResponse } from '@/api/types';
import { carryOut } from './carryOut';

export interface Carried {
  id: string;
  title: string;
  lines: string[];
}

interface CarriedState {
  done: Carried[];
  /** Taken by a phone that never said how it went. */
  unsure: ActionResponse[];
  clear: (id: string) => void;
}

export const useCarried = create<CarriedState>((set) => ({
  done: [],
  unsure: [],
  clear: (id) =>
    set((s) => ({ done: s.done.filter((d) => d.id !== id), unsure: s.unsure.filter((a) => a.id !== id) })),
}));

const wait = (ms: number) => new Promise<void>((done) => setTimeout(done, ms));

/** Android quietly ignores an alarm request from an app that is not in
 *  front, so this must be true each time, not only at the start. */
async function inFront(): Promise<boolean> {
  for (let i = 0; i < 16; i++) {
    if (AppState.currentState === 'active') return true;
    await wait(250);
  }
  return false;
}

async function setOne(api: AudaxityApi, action: ActionResponse, calendar: boolean, again: boolean) {
  if (!(await api.claimAction(action.id, again))) return;
  const lines = await carryOut(action, { alarm: true, calendar });
  const said = lines.length > 0 ? lines : ['Approved.'];
  useCarried.setState((s) => ({
    done: [...s.done, { id: action.id, title: action.title, lines: said }],
    unsure: s.unsure.filter((a) => a.id !== action.id),
  }));
  await api.actionCarried(action.id, said.join(' '));
}

/** The server writes to a connected Google Calendar; a second copy here
 *  would show the event twice. */
async function phoneCalendar(api: AudaxityApi): Promise<boolean> {
  try {
    return !(await api.googleStatus()).connected;
  } catch {
    return true;
  }
}

let running = false;

export async function carryOutWaiting(api: AudaxityApi): Promise<void> {
  // A browser cannot set anything: leave it for the phone.
  if (running || Platform.OS === 'web') return;
  running = true;
  try {
    const rows = await api.toCarryOut();
    useCarried.setState({ unsure: rows.filter((a) => a.carry === 'claimed') });
    const waiting = rows.filter((a) => a.carry === 'waiting');
    if (waiting.length === 0) return;
    const calendar = await phoneCalendar(api);
    for (const action of waiting) {
      if (!(await inFront())) return; // Still waiting; next time.
      await setOne(api, action, calendar, false);
      await wait(900); // The clock app comes and goes.
    }
  } catch {
    // Offline or locked. It stays waiting on the server.
  } finally {
    running = false;
  }
}

/** The user looked, and it was not there. */
export async function setItAgain(api: AudaxityApi, action: ActionResponse): Promise<void> {
  await setOne(api, action, await phoneCalendar(api), true);
}

/** The user looked, and it was. */
export async function itIsThere(api: AudaxityApi, action: ActionResponse): Promise<void> {
  await api.actionCarried(action.id, 'You said it was already set.');
  useCarried.getState().clear(action.id);
}
