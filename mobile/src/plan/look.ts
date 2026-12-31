/**
 * Looking at the plan outside a screen: for a question asked aloud or typed.
 */

import { readCalendar } from '@/actions/calendar';
import type { AudaxityApi } from '@/api/client';
import type { AskResult } from '@/api/types';
import { nextDay, planEntries } from './plan';
import { planAnswer, spokenParts, type PlanAsk, type PlanFacts } from './say';

/** Far enough past the day asked about to find another time. */
const PAST = 8;

export async function lookAtPlan(api: AudaxityApi, ask: Pick<PlanAsk, 'date' | 'days'>): Promise<PlanFacts> {
  const midnight = (date: string) => {
    const [y, m, d] = date.split('-').map(Number);
    return new Date(y, m - 1, d).getTime();
  };
  const [{ tasks }, { actions }, calendar] = await Promise.all([
    api.listTasks('pending'),
    api.listActions('executed'),
    readCalendar(midnight(ask.date), midnight(nextDay(ask.date, ask.days + PAST))).catch(() => ({
      // Said as "from your tasks only", which is then true.
      state: 'off' as const, events: [], links: {},
    })),
  ]);
  return {
    entries: planEntries({ tasks, actions, events: calendar.events, links: calendar.links }),
    tasks,
    events: calendar.events,
    calendarOn: calendar.state === 'on',
  };
}

/** Writes the answer the server left to the phone. Others pass through. */
export async function answerFromPlan(api: AudaxityApi, result: AskResult): Promise<AskResult> {
  if (!result.plan) return result;
  const facts = await lookAtPlan(api, result.plan);
  return {
    ...result,
    answer: planAnswer(result.plan, facts).text,
    // Reading it aloud sends the words away, so those are without names.
    speech_parts: spokenParts(planAnswer(result.plan, facts, { names: false }).text),
  };
}
