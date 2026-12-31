/**
 * React Query bindings.
 *
 * Polling exists because the pipeline is asynchronous: a session moves
 * through transcribing -> analyzing -> ready over tens of seconds, and the
 * user is watching. Polling stops once nothing is in flight.
 */

import {
  useMutation,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query';
import { useMemo } from 'react';

// Aliased: this module already exports a useSession() for conversations.
import { answerFromPlan } from '../plan/look';
import { useSession as useAuthSession } from '../store/session';
import { markTried, useSettings } from '../store/settings';
import { AudaxityApi } from './client';
import type {
  CardColor,
  ChatRequest,
  FeedbackRequest,
  SaveRequest,
  ParticipationRole,
  MemoryKind,
  SessionStatus,
  TaskStatus,
  ProfileLine,
  ProfileSection,
  ProfileReport,
} from './types';

/** Terminal states: nothing more will change on its own. */
const SETTLED: SessionStatus[] = ['ready', 'failed'];

export function useApi(): AudaxityApi | null {
  const baseUrl = useSettings((s) => s.baseUrl);
  const token = useAuthSession((s) => s.token);
  const signOut = useAuthSession((s) => s.signOut);
  return useMemo(
    () =>
      baseUrl
        ? new AudaxityApi(baseUrl, token, undefined, () => {
            // A token the server rejects is not a token. Clearing it sends
            // the app to the sign-in screen instead of leaving every button
            // failing with "Invalid credentials".
            void signOut();
          })
        : null,
    [baseUrl, token, signOut],
  );
}

export function useHealth() {
  const api = useApi();
  return useQuery({
    queryKey: ['health', api ? 'on' : 'off'],
    queryFn: () => api!.health(),
    enabled: !!api,
    retry: false,
    refetchInterval: 30000,
  });
}

/**
 * The Google connection, for Settings.
 *
 * No polling: it changes only when the user connects or disconnects, both of
 * which invalidate it explicitly. It does refetch on focus, because the
 * consent step finishes in a *different app* (the browser), so coming back to
 * Audaxity is exactly the moment the answer may have changed.
 */
export function useGoogleStatus() {
  const api = useApi();
  return useQuery({
    queryKey: ['google-status', api ? 'on' : 'off'],
    queryFn: () => api!.googleStatus(),
    enabled: !!api,
    retry: false,
    refetchOnWindowFocus: true,
    staleTime: 10000,
  });
}

export function useSessions() {
  const api = useApi();
  return useQuery({
    queryKey: ['sessions'],
    queryFn: async () => (await api!.listSessions()).sessions,
    enabled: !!api,
    // Keep polling only while something is still being processed.
    refetchInterval: (query) => {
      const data = query.state.data;
      if (!data) return false;
      return data.some((s) => !SETTLED.includes(s.status)) ? 4000 : false;
    },
  });
}

export function useSession(sessionId: string) {
  const api = useApi();
  return useQuery({
    queryKey: ['session', sessionId],
    queryFn: () => api!.getSession(sessionId),
    enabled: !!api && !!sessionId,
    refetchInterval: (query) =>
      query.state.data && SETTLED.includes(query.state.data.status)
        ? false
        : 3000,
  });
}

export function useTranscript(sessionId: string) {
  const api = useApi();
  return useQuery({
    queryKey: ['transcript', sessionId],
    queryFn: () => api!.getTranscript(sessionId),
    enabled: !!api && !!sessionId,
  });
}

export function useAnalysis(sessionId: string, status?: SessionStatus) {
  const api = useApi();
  const ready = status === 'ready' || status === 'analyzed';
  return useQuery({
    // The status is in the key so a re-analysis that finishes is fetched
    // fresh instead of showing the result it replaced.
    queryKey: ['analysis', sessionId, status],
    queryFn: () => api!.getAnalysis(sessionId),
    // 404 until the pipeline reaches analysis, so don't ask before then.
    enabled: !!api && !!sessionId && ready,
    retry: false,
  });
}

/** Ask the server to analyse a conversation again, e.g. after the model
 * was busy and the summary could not be made. */
export function useReanalyze() {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (sessionId: string) => api!.reanalyze(sessionId),
    onSuccess: (_data, sessionId) => {
      void queryClient.invalidateQueries({ queryKey: ['session', sessionId] });
      void queryClient.invalidateQueries({ queryKey: ['analysis', sessionId] });
      void queryClient.invalidateQueries({ queryKey: ['sessions'] });
    },
  });
}

/**
 * The capture receipt for one session.
 *
 * Unlike `useAnalysis`, this is enabled at EVERY status, including `failed`.
 * A receipt you can only see once the pipeline succeeded cannot answer the
 * question it exists for.
 */
export function useReceipt(sessionId: string) {
  const api = useApi();
  return useQuery({
    queryKey: ['receipt', sessionId],
    queryFn: () => api!.getReceipt(sessionId),
    enabled: !!api && !!sessionId,
  });
}

export function useOpenLoops() {
  const api = useApi();
  return useQuery({
    queryKey: ['open-loops'],
    queryFn: () => api!.openLoops(),
    enabled: !!api,
  });
}

export function useProfile() {
  const api = useApi();
  return useQuery({
    queryKey: ['profile'],
    queryFn: () => api!.profile(),
    enabled: !!api,
  });
}

/** Confirm, remove or refresh: each changes what the profile shows. */
export function useProfileAction() {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (args: {
      kind: 'confirm' | 'remove' | 'refresh';
      lineId?: string;
    }): Promise<ProfileReport | ProfileLine> =>
      args.kind === 'refresh'
        ? api!.refreshProfile()
        : args.kind === 'confirm'
          ? api!.confirmProfileLine(args.lineId!)
          : api!.removeProfileLine(args.lineId!),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['profile'] }),
  });
}

export function useTellProfile() {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (said: { section: ProfileSection; text: string }) =>
      api!.tellProfile(said.section, said.text),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['profile'] }),
  });
}

export function useKeepFeelings() {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (keep: boolean) => api!.keepFeelings(keep),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['profile'] }),
  });
}

export function useSessionUtterances(sessionId: string) {
  const api = useApi();
  return useQuery({
    queryKey: ['utterances', sessionId],
    queryFn: () => api!.utterancesForSession(sessionId),
    enabled: !!api && !!sessionId,
  });
}

/**
 * Asking is a mutation, not a query.
 *
 * Deliberate: a question is a thing the user does once, and caching it by
 * text would re-show a stale answer for a question whose evidence has since
 * changed.
 */
/**
 * One turn of chat.
 *
 * The thread id comes back in the reply rather than being invented here,
 * so the first message and every follow-up go through the same path and
 * the server stays the only place that knows what a thread has narrowed
 * to.
 */
/**
 * One day's ring.
 *
 * Refetches while the day is today, because a conversation recorded five
 * minutes ago is still moving through the pipeline and its arc grows denser
 * as utterances land. A past day is settled and polling it would be waste.
 */
export function useDay(date: string | null) {
  const api = useApi();
  return useQuery({
    queryKey: ['day', date ?? 'today'],
    queryFn: () => api!.day(date),
    enabled: !!api,
    refetchInterval: (query) =>
      query.state.data?.is_today ? 20000 : false,
  });
}

/** The date strip. Includes empty days: the gap is the information. */
export function useDays(limit = 14) {
  const api = useApi();
  return useQuery({
    queryKey: ['days', limit],
    queryFn: () => api!.days(limit),
    enabled: !!api,
  });
}

/**
 * What the records noticed.
 *
 * Short cache: this is the first thing on the day screen and the user
 * acts on it, so a stale list showing a commitment they just closed is
 * worse than a refetch.
 */
export function useNoticings(limit?: number) {
  const api = useApi();
  return useQuery({
    queryKey: ['noticings', limit ?? 'default'],
    queryFn: () => api!.noticings(limit),
    enabled: !!api,
    staleTime: 30000,
  });
}

export function useWeeklyReview(end?: string | null) {
  const api = useApi();
  return useQuery({
    queryKey: ['review', 'week', end ?? 'now'],
    queryFn: () => api!.weeklyReview(end),
    enabled: !!api,
  });
}

/** Pulled, never pushed: only fetched when a person is actually opened. */
export function usePrepBrief(personId: string | null) {
  const api = useApi();
  return useQuery({
    queryKey: ['prep-brief', personId],
    queryFn: () => api!.prepBrief(personId!),
    enabled: !!api && !!personId,
  });
}

export function useStorageReport() {
  const api = useApi();
  return useQuery({
    queryKey: ['storage'],
    queryFn: () => api!.storageReport(),
    enabled: !!api,
  });
}

export function usePurgeAudio() {
  const api = useApi();
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (olderThanDays: number) => api!.purgeAudio(olderThanDays),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['storage'] });
      // A receipt reports what audio is still held, so it changes too.
      void qc.invalidateQueries({ queryKey: ['receipt'] });
    },
  });
}

export function useSavedItems(limit = 50) {
  const api = useApi();
  return useQuery({
    queryKey: ['saved', limit],
    queryFn: () => api!.savedItems(limit),
    enabled: !!api,
  });
}

export function useSaveItem() {
  const api = useApi();
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: SaveRequest) => api!.saveItem(body),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['saved'] });
      // A saved item belongs to a day, so the ring and the strip change.
      void qc.invalidateQueries({ queryKey: ['day'] });
      void qc.invalidateQueries({ queryKey: ['days'] });
    },
  });
}

export function useDeleteSavedItem() {
  const api = useApi();
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => api!.deleteSavedItem(id),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['saved'] });
      void qc.invalidateQueries({ queryKey: ['day'] });
    },
  });
}

export function useChat() {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: ChatRequest) => api!.chat(body),
    onSuccess: (reply) => {
      void queryClient.invalidateQueries({ queryKey: ['chat', 'threads'] });
      queryClient.setQueryData(['chat', 'thread', reply.thread_id], undefined);
    },
  });
}

export function useChatThreads() {
  const api = useApi();
  return useQuery({
    queryKey: ['chat', 'threads'],
    queryFn: () => api!.chatThreads(),
    enabled: !!api,
  });
}

export function useAskQuestion() {
  const api = useApi();
  return useMutation({
    mutationFn: (text: string) => api!.askQuestion(text),
  });
}

export function useMemoryChanges() {
  const api = useApi();
  return useQuery({
    queryKey: ['memory-changes'],
    queryFn: () => api!.memoryChanges(),
    enabled: !!api,
  });
}

export function useMemoryHistory(key: string | null) {
  const api = useApi();
  return useQuery({
    queryKey: ['memory-history', key],
    queryFn: () => api!.memoryHistory(key!),
    enabled: !!api && !!key,
  });
}

export function useAddParticipant(sessionId: string) {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      name,
      role,
    }: {
      name: string;
      role?: ParticipationRole;
    }) => api!.addParticipant(sessionId, name, role),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['session', sessionId] });
      // Labelling changes who questions can narrow to, and can fill in a
      // task's owner, so both are refetched.
      void queryClient.invalidateQueries({ queryKey: ['people'] });
      void queryClient.invalidateQueries({ queryKey: ['open-loops'] });
      void queryClient.invalidateQueries({ queryKey: ['tasks'] });
    },
  });
}

export function useRemoveParticipant(sessionId: string) {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (personId: string) =>
      api!.removeParticipant(sessionId, personId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['session', sessionId] });
      void queryClient.invalidateQueries({ queryKey: ['people'] });
    },
  });
}

export function usePeople() {
  const api = useApi();
  return useQuery({
    queryKey: ['people'],
    queryFn: () => api!.listPeople(),
    enabled: !!api,
  });
}

/** Any edit to identity can re-bucket the ledger, so both refetch. */
function invalidatePeople(queryClient: ReturnType<typeof useQueryClient>) {
  void queryClient.invalidateQueries({ queryKey: ['people'] });
  void queryClient.invalidateQueries({ queryKey: ['open-loops'] });
  void queryClient.invalidateQueries({ queryKey: ['tasks'] });
}

export function useUpdatePerson() {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (args: {
      personId: string;
      patch: { name?: string; is_self?: boolean };
    }) => api!.updatePerson(args.personId, args.patch),
    onSuccess: () => invalidatePeople(queryClient),
  });
}

export function useMergePeople() {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (args: { personId: string; otherId: string }) =>
      api!.mergePeople(args.personId, args.otherId),
    onSuccess: () => invalidatePeople(queryClient),
  });
}

export function useAddAlias() {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (args: { personId: string; alias: string }) =>
      api!.addAlias(args.personId, args.alias),
    onSuccess: () => invalidatePeople(queryClient),
  });
}

export function useVoiceStatus() {
  const api = useApi();
  return useQuery({
    queryKey: ['voice-status', api ? 'on' : 'off'],
    queryFn: () => api!.voiceStatus(),
    enabled: !!api,
  });
}

export function useVoiceEnrol() {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (clips: { uri: string; durationS: number }[]) =>
      api!.voiceEnrol(clips),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['voice-status'] });
      // Attribution changes once a voiceprint exists, so the ledger's
      // buckets can shift. Refetch rather than show a stale split.
      void queryClient.invalidateQueries({ queryKey: ['open-loops'] });
    },
  });
}

export function useVoiceSample() {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (clip: { uri: string; durationS: number }) => api!.voiceSample(clip),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['voice-status'] }),
  });
}

export function useVoiceForget() {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => api!.voiceForget(),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['voice-status'] });
      void queryClient.invalidateQueries({ queryKey: ['open-loops'] });
    },
  });
}

export function usePendingActions() {
  const api = useApi();
  return useQuery({
    queryKey: ['actions', 'pending'],
    queryFn: () => api!.listPendingActions(),
    enabled: !!api,
    refetchInterval: 10000,
  });
}

export function useTasks(status?: TaskStatus) {
  const api = useApi();
  return useQuery({
    queryKey: ['tasks', status ?? 'all'],
    queryFn: async () => (await api!.listTasks(status)).tasks,
    enabled: !!api,
  });
}

export function useMemories(kind?: MemoryKind, conflictsOnly = false) {
  const api = useApi();
  return useQuery({
    queryKey: ['memory', kind ?? 'all', conflictsOnly],
    queryFn: async () =>
      (await api!.listMemories(kind, conflictsOnly)).memories,
    enabled: !!api,
  });
}

export function useApproveAction() {
  const api = useApi();
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => api!.approveAction(id),
    onSuccess: () => {
      markTried('answered');
      void qc.invalidateQueries({ queryKey: ['actions'] });
      void qc.invalidateQueries({ queryKey: ['tasks'] });
    },
  });
}

export function useRejectAction() {
  const api = useApi();
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, reason }: { id: string; reason?: string }) =>
      api!.rejectAction(id, reason),
    onSuccess: () => {
      markTried('answered');
      void qc.invalidateQueries({ queryKey: ['actions'] });
    },
  });
}

export function useCompleteTask() {
  const api = useApi();
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, done }: { id: string; done: boolean }) =>
      api!.updateTask(id, { status: done ? 'done' : 'pending' }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['tasks'] }),
  });
}

export function useMarkImportant() {
  const api = useApi();
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, important }: { id: string; important: boolean }) =>
      api!.updateTask(id, { important }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['tasks'] }),
  });
}

/**
 * Answering "who said this?".
 *
 * A one-tap correction, which is why the attribution is allowed to stay
 * open rather than guessing: an unresolved speaker is a question the user
 * can settle in a second, and settling it is more valuable than any
 * inference we could have made.
 */
export function useSetTaskOwner() {
  const api = useApi();
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, owner }: { id: string; owner: string }) =>
      api!.updateTask(id, { owner }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['tasks'] });
      void qc.invalidateQueries({ queryKey: ['open-loops'] });
      void qc.invalidateQueries({ queryKey: ['people'] });
      void qc.invalidateQueries({ queryKey: ['actions'] });
    },
  });
}

export function useDeleteSession() {
  const api = useApi();
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => api!.deleteSession(id),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['sessions'] });
      void qc.invalidateQueries({ queryKey: ['memory'] });
      void qc.invalidateQueries({ queryKey: ['tasks'] });
      void qc.invalidateQueries({ queryKey: ['actions'] });
    },
  });
}

export function useEditAction() {
  const api = useApi();
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({
      id,
      patch,
    }: {
      id: string;
      patch: { title?: string; date?: string; time?: string; message?: string };
    }) => api!.editAction(id, patch),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['actions'] }),
  });
}

export function useSendFeedback() {
  const api = useApi();
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: FeedbackRequest) => api!.sendFeedback(body),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['preferences'] }),
  });
}

/** What has been learnt from feedback: the instructions now in force. */
export function usePreferences() {
  const api = useApi();
  return useQuery({
    queryKey: ['preferences'],
    queryFn: () => api!.preferences(),
    enabled: !!api,
  });
}

export function useForgetPreference() {
  const api = useApi();
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => api!.forgetPreference(id),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['preferences'] }),
  });
}

export function useBriefing() {
  const api = useApi();
  return useQuery({
    queryKey: ['briefing'],
    queryFn: () => api!.briefing(),
    enabled: !!api,
    staleTime: 60000,
  });
}

export function useAsk() {
  const api = useApi();
  const tz = useSettings((s) => s.tz);
  return useMutation({
    mutationFn: async (question: string) => answerFromPlan(api!, await api!.ask(question, tz)),
    onSuccess: () => markTried('asked'),
  });
}

export function useAskByVoice() {
  const api = useApi();
  const tz = useSettings((s) => s.tz);
  return useMutation({
    mutationFn: async (uri: string) => {
      const heard = await api!.askByVoice(uri, tz);
      return { ...heard, result: await answerFromPlan(api!, heard.result) };
    },
    onSuccess: () => markTried('asked'),
  });
}

/**
 * What happened on a day, as opposed to how much of it was recorded.
 *
 * Separate from `useDay` rather than folded into it: the ring is drawn
 * constantly while recording, and re-pulling every commitment and quote
 * twenty seconds apart to redraw a dial would be wasteful. This one is
 * read when somebody asks what happened.
 */
export function useDayRecap(date: string | null, enabled = true) {
  const api = useApi();
  return useQuery({
    queryKey: ['day-recap', date ?? 'today'],
    queryFn: () => api!.dayRecap(date),
    enabled: !!api && enabled,
  });
}

/**
 * Settling a contradiction.
 *
 * Invalidates every memory view, because resolving one conflict changes
 * which version is current in all of them, and a list still showing the
 * rejected version as live is the exact confusion this feature exists to
 * remove.
 */
export function useResolveMemoryConflict() {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => api!.resolveMemoryConflict(id),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['memory'] });
      void queryClient.invalidateQueries({ queryKey: ['memory-changes'] });
      void queryClient.invalidateQueries({ queryKey: ['memory-history'] });
    },
  });
}

/** Rewriting a fact. The original is kept as history, not overwritten. */
export function useCorrectMemory() {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: { id: string; content: string; name?: string }) =>
      api!.correctMemory(input.id, input.content, input.name),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['memory'] });
      void queryClient.invalidateQueries({ queryKey: ['memory-changes'] });
      void queryClient.invalidateQueries({ queryKey: ['memory-history'] });
    },
  });
}

/**
 * One day of the Lifeline. Today refreshes every 20 s so a live branch
 * visibly grows; past days never change, so they are not polled.
 */
export function useLifeline(date: string | null, enabled = true) {
  const api = useApi();
  return useQuery({
    queryKey: ['lifeline', date ?? 'today'],
    queryFn: () => api!.lifeline(date),
    enabled: !!api && enabled,
    refetchInterval: date === null ? 20_000 : false,
  });
}

/** Every day since the first recording, for the calendar and Life view. */
export function useLife() {
  const api = useApi();
  return useQuery({
    queryKey: ['life'],
    queryFn: () => api!.life(),
    enabled: !!api,
    staleTime: 5 * 60_000,
  });
}

// --- who said each line, one conversation's assistant, the account ---

export function useSetSpeaker(sessionId: string) {
  const api = useApi();
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, who }: { id: string; who: { person_id?: string; me?: boolean } }) =>
      api!.setSpeaker(id, who),
    onSuccess: () => {
      // Naming a voice moves the promises made in it.
      for (const key of ['voice-status', 'tasks', 'actions', 'open-loops', 'people', 'briefing']) {
        void qc.invalidateQueries({ queryKey: [key] });
      }
      void qc.invalidateQueries({ queryKey: ['analysis', sessionId] });
      void qc.invalidateQueries({ queryKey: ['utterances', sessionId] });
    },
  });
}

export function useAskSuggestions(sessionId: string) {
  const api = useApi();
  return useQuery({
    queryKey: ['ask-suggestions', sessionId],
    queryFn: () => api!.askSuggestions(sessionId),
    enabled: !!api && !!sessionId,
    // They follow the summary, which can still arrive after a failed one.
    staleTime: 5 * 60 * 1000,
  });
}

/** A mutation for the same reason Ask is: each question is asked once. */
export function useAskConversation(sessionId: string) {
  const api = useApi();
  return useMutation({
    mutationFn: (question: string) => api!.askConversation(sessionId, question),
  });
}

export function useExportAccount() {
  const api = useApi();
  return useMutation({ mutationFn: () => api!.exportAccount() });
}

export function useEraseAccount() {
  const api = useApi();
  return useMutation({ mutationFn: (password: string) => api!.eraseAccount(password) });
}

/** `fresh` counts again on opening; without it a minute-old answer will do. */
export function useStanding(fresh = false) {
  const api = useApi();
  const tz = useSettings((s) => s.tz);
  const userId = useAuthSession((s) => s.account?.userId);
  return useQuery({
    queryKey: ['standing', userId, tz],
    queryFn: () => api!.standing(tz),
    enabled: !!api && !!userId,
    staleTime: 60_000,
    refetchOnMount: fresh ? 'always' : true,
  });
}

/** The name and colour on the profile card. */
export function useUpdateProfile() {
  const api = useApi();
  const queries = useQueryClient();
  return useMutation({
    mutationFn: (patch: { display_name?: string; card_color?: CardColor }) => api!.updateMe(patch),
    onSuccess: async (_, patch) => {
      const { token, account, signIn } = useAuthSession.getState();
      if (patch.display_name && token && account) {
        await signIn(token, { ...account, displayName: patch.display_name });
        // Whose promise it is follows the name.
        for (const key of ['tasks', 'people', 'open-loops', 'briefing', 'lifeline']) {
          void queries.invalidateQueries({ queryKey: [key] });
        }
      }
      await queries.invalidateQueries({ queryKey: ['standing'] });
    },
  });
}

/** Whether to ask "how would you feel without Audaxity?", once. */
export function useSurvey() {
  const api = useApi();
  return useQuery({
    queryKey: ['survey'],
    queryFn: () => api!.surveyState(),
    enabled: !!api,
    staleTime: 60 * 60 * 1000,
  });
}

export function useAnswerSurvey() {
  const api = useApi();
  const queries = useQueryClient();
  return useMutation({
    mutationFn: (answer: 'very' | 'somewhat' | 'not') => api!.answerSurvey(answer),
    onSuccess: (state) => queries.setQueryData(['survey'], state),
  });
}
