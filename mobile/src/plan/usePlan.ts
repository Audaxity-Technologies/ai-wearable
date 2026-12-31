/**
 * The plan, put together: tasks and approved reminders from the server, and
 * the phone's own calendar, which stays on the phone.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useMemo, useState } from 'react';

import { readCalendar } from '@/actions/calendar';
import { followMove, followRemoval, timed } from '@/actions/moveTask';
import { wallClock } from '@/actions/when';
import { useApi, useTasks } from '@/api/hooks';
import type { ActionResponse, NewTask, TaskResponse } from '@/api/types';
import { nextDay, planEntries, whenSaid, type PlanEntry } from './plan';

const midnight = (date: string) => {
  const [y, m, d] = date.split('-').map(Number);
  return new Date(y, m - 1, d).getTime();
};

/** Everything from `from` for so many days. */
export function usePlan(from: string, days: number, enabled = true) {
  const api = useApi();
  const tasks = useTasks('pending');
  const spoken = useQuery({
    queryKey: ['actions', 'executed'],
    queryFn: async () => (await api!.listActions('executed')).actions,
    enabled: enabled && !!api,
    staleTime: 60_000,
  });
  const calendar = useQuery({
    queryKey: ['calendar', from, days],
    queryFn: () => readCalendar(midnight(from), midnight(nextDay(from, days))),
    enabled,
  });
  const entries = useMemo(
    () =>
      planEntries({
        tasks: tasks.data ?? [],
        actions: spoken.data,
        events: calendar.data?.events,
        links: calendar.data?.links,
      }),
    [tasks.data, spoken.data, calendar.data],
  );
  return { entries, tasks, calendar, spoken };
}

function useSettled() {
  const qc = useQueryClient();
  return () => {
    for (const key of ['tasks', 'actions', 'open-loops', 'calendar']) {
      void qc.invalidateQueries({ queryKey: [key] });
    }
  };
}

export function useCreateTask() {
  const api = useApi();
  const settled = useSettled();
  return useMutation({ mutationFn: (task: NewTask) => api!.createTask(task), onSuccess: settled });
}

export interface TaskPatch {
  title?: string;
  due_date?: string;
  due_time?: string;
  duration_min?: number;
}

/** Changes a task, and takes its reminder and calendar entry along. Gives
 *  back what was done, in words. */
export function useMoveTask() {
  const api = useApi();
  const settled = useSettled();
  return useMutation({
    mutationFn: async ({ task, patch }: { task: TaskResponse; patch: TaskPatch }) =>
      followMove(task, await api!.updateTask(task.id, patch as Record<string, unknown>)),
    onSuccess: settled,
  });
}

/** Removes a task, with its reminder, its calendar entry and what was waiting
 *  in Approvals about it. Here and not on the card: the card goes with it. */
export function useRemoveTask() {
  const api = useApi();
  const settled = useSettled();
  return useMutation({
    mutationFn: async (task: TaskResponse) => {
      await api!.updateTask(task.id, { status: 'cancelled' });
      await followRemoval(task);
    },
    onSuccess: settled,
  });
}

/** The same for a reminder asked for in Live, which has no task. */
export function useRemoveReminder() {
  const api = useApi();
  const settled = useSettled();
  return useMutation({
    mutationFn: async (action: ActionResponse) => {
      await api!.removeAction(action.id);
      await followRemoval(timed(action));
    },
    onSuccess: settled,
  });
}

/** The other half of a clash, moved out of the way. Null until one was. */
export function useMoveOther() {
  const move = useMoveTask();
  const [said, setSaid] = useState<string[]>([]);
  async function moveOther(entry: PlanEntry, at: number) {
    if (!entry.task) return;
    try {
      const lines = await move.mutateAsync({ task: entry.task, patch: patchFor(at, entry.task.tz) });
      setSaid([`“${entry.title}” is now ${whenSaid(at, entry.start)}.`, ...lines]);
    } catch {
      // `error` is shown by whoever asked.
    }
  }
  return { moveOther, said, busy: move.isPending, error: move.error };
}

/** The third way out of a clash: a drafted message, which waits in Approvals.
 *  Nothing moves until the user moves it. */
export function useAskAnotherTime() {
  const api = useApi();
  const queries = useQueryClient();
  const draft = useMutation({
    mutationFn: ({
      what,
      times,
      tz,
    }: {
      what: { action_id: string } | { task_id: string };
      times: number[];
      tz?: string;
    }) => api!.askAnotherTime(what, times.map((at) => wallClock(at, tz))),
    onSuccess: () => void queries.invalidateQueries({ queryKey: ['actions'] }),
  });
  return {
    askTo: draft.mutate,
    drafted: draft.data?.payload.message ?? null,
    busy: draft.isPending,
    error: draft.error,
  };
}

/** An instant as the day and hour a task keeps. */
export const patchFor = (at: number, tz?: string): TaskPatch => {
  const { date, time } = wallClock(at, tz);
  return { due_date: date, due_time: time };
};
