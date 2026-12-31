/**
 * HTTP client for the Audaxity backend.
 *
 * The base URL is a runtime setting, not a build constant: during development
 * the phone has to reach a laptop by LAN IP, and that address changes. See
 * the Settings screen.
 */

import { File, UploadType } from 'expo-file-system';
import { Platform } from 'react-native';

import { filePart } from './filePart';
import { lockHeaders, proveItsYou, useLock, type Proof } from '@/store/lock';

import type {
  LockStatus,
  ConversationAnswer,
  SpeakerResult,
  SpeakResponse,
  VoiceAskResult,
  ChatReply,
  ChatRequest,
  ChatThread,
  ActionResponse,
  ActionStatus,
  ActionType,
  AnalysisResponse,
  AskResult,
  CaptureReceipt,
  DayRecap,
  FeedbackRequest,
  Preference,
  LifelineDay,
  LifeSpan,
  CardColor,
  Standing,
  DayRing,
  DaySummaryList,
  NoticingList,
  PrepBrief,
  PurgeResult,
  SaveRequest,
  SavedItemList,
  SavedItemResponse,
  StorageReport,
  WeeklyReview,
  HealthResponse,
  IngestAccepted,
  MemoryKind,
  MemoryChange,
  MemoryResponse,
  OpenLoopLedger,
  QuestionAnswer,
  ParticipationRole,
  PeopleList,
  PersonSummary,
  SessionSummary,
  NewTask,
  TaskResponse,
  TaskStatus,
  TranscriptResponse,
  UtteranceList,
  VoiceStatus,
  ProfileLine,
  ProfileSection,
  ProfileReport,
  ProfileView,
} from './types';

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly code?: string,
  ) {
    super(message);
    this.name = 'ApiError';
  }
}

/** Network failure, as opposed to the server rejecting the request. */
/** Pauses between read retries: about 50 seconds in all, the time the
 *  free host takes to wake. */
const WAKE_WAITS_MS = [2500, 5000, 10000, 15000, 15000];
/** What the host's proxy answers while the server is not up. */
const WAKING_STATUS = [502, 503, 504];

export class NetworkError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'NetworkError';
  }
}

export interface ListParams {
  [key: string]: string | number | boolean | undefined | null;
}

function buildUrl(baseUrl: string, path: string, params?: ListParams): string {
  const root = baseUrl.replace(/\/+$/, '');
  const url = new URL(`${root}/v1${path}`);
  if (params) {
    for (const [key, value] of Object.entries(params)) {
      if (value !== undefined && value !== null && value !== '') {
        url.searchParams.set(key, String(value));
      }
    }
  }
  return url.toString();
}

/**
 * Multipart form fields for a coarse place, or nothing at all.
 *
 * Every field is omitted when absent rather than sent empty: the backend
 * treats a missing place as a first-class state, and a blank string would
 * make a segment look as though a location was attempted.
 */
function placeParameters(
  place:
    | {
        lat: number | null;
        lon: number | null;
        accuracyM: number | null;
        label: string | null;
        locality: string | null;
        region: string | null;
        country: string | null;
      }
    | null
    | undefined,
): Record<string, string> {
  if (!place || place.lat === null || place.lon === null) return {};
  const fields: Record<string, string> = {
    place_lat: String(place.lat),
    place_lon: String(place.lon),
  };
  if (place.accuracyM !== null) {
    fields.place_accuracy_m = String(place.accuracyM);
  }
  if (place.label) fields.place_label = place.label;
  if (place.locality) fields.place_locality = place.locality;
  if (place.region) fields.place_region = place.region;
  if (place.country) fields.place_country = place.country;
  return fields;
}

/** A recording as part of a form. A browser has its own kind of file. */
async function attach(form: FormData, field: string, uri: string, name: string, mime = 'audio/m4a') {
  if (Platform.OS === 'web') {
    form.append(field, await (await fetch(uri)).blob(), name);
  } else {
    form.append(field, filePart(await new File(uri).bytes(), name, mime) as unknown as Blob);
  }
}

export class AudaxityApi {
  constructor(
    private readonly baseUrl: string,
    /** Bearer token. Null before sign-in: only /health and auth work then. */
    private readonly token: string | null = null,
    // 60 s: an answer that waits on a busy AI model can take over 30 s,
    // and being cut off then read as "cannot reach the server".
    private readonly timeoutMs = 60000,
    /**
     * Called when the server rejects our token.
     *
     * Without this the app holds a token the server will never accept and
     * every screen fails with "Invalid credentials" and no way out - which
     * is what happens whenever the backend's signing secret changes, or the
     * account is served from a different data directory. A dead end the user
     * cannot escape is worse than being signed out.
     *
     * Not called for the auth routes themselves: a failed sign-in is a wrong
     * password, not a stale session.
     */
    private readonly onUnauthorized: (() => void) | null = null,
  ) {}

  private authHeaders(path = ''): Record<string, string> {
    return this.token
      ? { Authorization: `Bearer ${this.token}`, ...lockHeaders(path) }
      : {};
  }

  private async send(url: string, init: RequestInit): Promise<Response> {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), this.timeoutMs);
    try {
      return await fetch(url, {
        ...init,
        headers: { ...this.authHeaders(url), ...(init.headers ?? {}) },
        signal: controller.signal,
      });
    } finally {
      clearTimeout(timer);
    }
  }

  /**
   * "Cannot reach the server" as opposed to "the server said no": the app
   * keeps recording offline in this case. Said in words a person can act
   * on; the server's address is not one of them.
   */
  private unreachable(error: unknown): NetworkError {
    const timedOut = error instanceof Error && error.name === 'AbortError';
    // The person is told about the connection; the phone's log has the cause,
    // which once was not the connection at all.
    if (!timedOut) console.warn('request not sent:', error instanceof Error ? error.message : error);
    return new NetworkError(
      timedOut
        ? 'Audaxity took too long to answer. Please try again.'
        : 'Can’t reach Audaxity right now. Check your connection and try again.',
    );
  }

  /** The host's proxy answering for a server that is not up. Our own
   *  server's errors are JSON; the proxy's are not. */
  private waking(response: Response): boolean {
    return (
      WAKING_STATUS.includes(response.status) &&
      !(response.headers.get('content-type') ?? '').includes('json')
    );
  }

  private async request<T>(
    path: string,
    init: RequestInit = {},
    params?: ListParams,
    /** Asked again after "is it you?". */
    proved = false,
  ): Promise<T> {
    const url = buildUrl(this.baseUrl, path, params);
    // The proof this was sent with: an old request coming back must not
    // lock an app that has been opened since.
    const proof = useLock.getState().token;
    const method = (init.method ?? 'GET').toUpperCase();

    // Reads are retried while the server is waking or restarting: the free
    // host sleeps after 15 idle minutes and answers 502/503 (or not at all)
    // for up to a minute while it starts. A read is safe to repeat; writes
    // are not, so they fail at once and say so.
    const waits = method === 'GET' ? WAKE_WAITS_MS : [];
    let response: Response | null = null;
    for (let attempt = 0; ; attempt++) {
      try {
        response = await this.send(url, init);
        if (!this.waking(response) || attempt >= waits.length) break;
      } catch (error) {
        const timedOut = error instanceof Error && error.name === 'AbortError';
        if (timedOut || attempt >= waits.length) throw this.unreachable(error);
      }
      await new Promise((resolve) => setTimeout(resolve, waits[attempt]));
    }
    if (this.waking(response)) {
      throw new NetworkError('Audaxity is starting up. Try again in a minute.');
    }

    if (!response.ok) {
      if (
        response.status === 401 &&
        this.token &&
        !path.startsWith('/auth/')
      ) {
        this.onUnauthorized?.();
      }
      let code: string | undefined;
      let message = `Request failed (${response.status})`;
      try {
        const body = await response.json();
        code = body?.code;
        message = body?.message ?? message;
      } catch {
        // Non-JSON error body; keep the status-based message.
      }
      if (code === 'locked' && proof === useLock.getState().token) {
        useLock.getState().close();
      }
      // Worth proving again, so ask here, once, for every screen.
      if (code === 'confirm_unlock' && !proved && (await proveItsYou(message))) {
        return this.request<T>(path, init, params, true);
      }
      throw new ApiError(message, response.status, code);
    }

    if (response.status === 204) return undefined as T;
    return (await response.json()) as T;
  }

  // --- the privacy lock ---
  lockStatus = (deviceId: string) =>
    this.request<LockStatus>('/lock', {}, { device_id: deviceId });

  private lockPost = <T>(path: string, body: object, method = 'POST') =>
    this.request<T>(`/lock${path}`, {
      method,
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });

  /** With a PIN, the account password, or this phone's signature. */
  openLock = (
    way:
      | { pin: string }
      | { password: string }
      | { device_id: string; challenge: string; signature: string },
  ) => this.lockPost<Proof & { failed_since: number; pin_off: boolean }>('/open', way);

  lockChallenge = (deviceId: string) =>
    this.lockPost<{ challenge: string }>('/challenge', { device_id: deviceId });

  setLockPin = (pin: string) => this.lockPost<Proof>('/pin', { pin });

  renewLock = () => this.lockPost<Proof>('/renew', {});

  setLockAfter = (seconds: number) =>
    this.lockPost<void>('', { after_seconds: seconds }, 'PATCH');

  addLockDevice = (deviceId: string, publicKey: string) =>
    this.lockPost<void>('/device', { device_id: deviceId, public_key: publicKey });

  removeLockDevice = (deviceId: string) =>
    this.request<void>(`/lock/device/${encodeURIComponent(deviceId)}`, { method: 'DELETE' });

  lockEverywhere = () => this.lockPost<void>('/everywhere', {});

  turnLockOff = () => this.request<void>('/lock', { method: 'DELETE' });

  privateConversations = async () =>
    (await this.request<{ sessions: SessionSummary[] }>('/lock/private')).sessions;

  setPrivate = (sessionId: string, on: boolean) =>
    this.lockPost<void>(`/private/${sessionId}`, { private: on });

  // --- auth ---
  register = (body: {
    email: string;
    password: string;
    display_name?: string;
    tz?: string;
  }) =>
    this.request<{ id: string; email: string; display_name: string; tz: string }>(
      '/auth/register',
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      },
    );

  login = (email: string, password: string) =>
    this.request<{
      access_token: string;
      user_id: string;
      email: string;
      display_name: string;
      tz: string;
    }>('/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email, password }),
    });

  me = () =>
    this.request<{
      id: string;
      email: string;
      display_name: string;
      tz: string;
      briefing_time: string;
      briefing_enabled: boolean;
    }>('/auth/me');

  updateMe = (patch: {
    tz?: string;
    display_name?: string;
    card_color?: CardColor;
    briefing_time?: string;
    briefing_enabled?: boolean;
  }) =>
    this.request<{ briefing_time: string; briefing_enabled: boolean }>(
      '/auth/me',
      {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(patch),
      },
    );

  // --- integrations (phase 10) ---

  /** What the Settings screen renders. Carries no token material. */
  googleStatus = () =>
    this.request<{
      connected: boolean;
      email: string;
      scopes: string[];
      connected_at: string | null;
      needs_reconnect: boolean;
      detail: string;
      can_create_calendar_events: boolean;
      can_draft_email: boolean;
      token_can_send_email: boolean;
    }>('/integrations/google/status');

  /**
   * Returns a URL to open in the SYSTEM browser.
   *
   * Not a webview: Google rejects OAuth in embedded webviews with
   * `disallowed_useragent`, and rightly so - a webview lets the host app read
   * what the user types into Google's own login form.
   */
  googleConnect = () =>
    this.request<{ authorization_url: string; note: string }>(
      '/integrations/google/connect',
      { method: 'POST' },
    );

  googleDisconnect = () =>
    this.request<void>('/integrations/google', { method: 'DELETE' });

  // --- devices and notifications ---
  registerDevice = (body: {
    device_id: string;
    platform: 'ios' | 'android' | 'web';
    name?: string;
    push_token?: string | null;
  }) =>
    this.request<{ id: string; has_push_token: boolean }>('/devices', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });

  /** Ask the backend to send this account a wake-up notification. */
  requestWake = (reason: string) =>
    this.request<{ sent: number; failed: number; detail: string }>('/wake', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ reason, source: 'app' }),
    });

  briefing = () =>
    this.request<{
      greeting: string;
      headline: string;
      body: string;
      is_empty: boolean;
      due_today: string[];
      overdue: string[];
      needs_clarification: string[];
      pending_approvals: number;
    }>('/briefing');

  // --- health ---
  health = () => this.request<HealthResponse>('/health');

  // --- sessions ---
  openSession = (tz: string, title?: string) =>
    this.request<SessionSummary>('/sessions', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        tz,
        title,
        started_at: new Date().toISOString(),
      }),
    });

  closeSession = (sessionId: string) =>
    this.request<SessionSummary>(`/sessions/${sessionId}/close`, {
      method: 'POST',
    });

  listSessions = () =>
    this.request<{ sessions: SessionSummary[] }>('/sessions');

  getSession = (sessionId: string) =>
    this.request<SessionSummary>(`/sessions/${sessionId}`);

  getTranscript = (sessionId: string) =>
    this.request<TranscriptResponse>(`/sessions/${sessionId}/transcript`);

  getAnalysis = (sessionId: string) =>
    this.request<AnalysisResponse>(`/sessions/${sessionId}/analysis`);

  /** Run the analysis again on the kept transcript (no re-transcription). */
  reanalyze = (sessionId: string) =>
    this.request<SessionSummary>(`/sessions/${sessionId}/analyze`, { method: 'POST' });

  deleteSession = (sessionId: string) =>
    this.request<void>(`/sessions/${sessionId}`, { method: 'DELETE' });

  /**
   * Upload one audio segment.
   *
   * Uses expo-file-system's native multipart upload rather than `fetch` with
   * a FormData part. React Native 0.88 rejects the old `{uri, name, type}`
   * FormData shape with "Unsupported FormDataPart implementation", and
   * streaming from disk natively also avoids loading the audio into JS memory.
   *
   * Idempotent on `segmentId`: a retry returns `duplicate: true` and creates
   * nothing, which is what makes the offline outbox safe to flush repeatedly.
   */
  uploadSegment = async (args: {
    segmentId: string;
    sessionId: string;
    seq: number;
    startedAt: string;
    durationS: number;
    uri: string;
    mimeType?: string;
    /** Loudest sample, 0..32767. Omitted when the device did not measure. */
    peak?: number | null;
    /** Milliseconds measured as sound. Omitted when unmeasured. */
    speechMs?: number | null;
    /** Coarse place, already rounded on the device. Omitted when absent. */
    place?: {
      lat: number | null;
      lon: number | null;
      accuracyM: number | null;
      label: string | null;
      locality: string | null;
      region: string | null;
      country: string | null;
    } | null;
  }): Promise<IngestAccepted> => {
    const url = buildUrl(this.baseUrl, '/ingest/audio');

    let result: { status: number; body: string };
    try {
      const file = new File(args.uri);
      result = await file.upload(url, {
        httpMethod: 'POST',
        headers: this.authHeaders(),
        uploadType: UploadType.MULTIPART,
        fieldName: 'file',
        mimeType: args.mimeType ?? 'audio/m4a',
        parameters: {
          segment_id: args.segmentId,
          session_id: args.sessionId,
          seq: String(args.seq),
          started_at: args.startedAt,
          duration_s: String(args.durationS),
          source: 'phone',
          // What the recorder measured, when it measured anything. Omitted
          // rather than sent as 0, because the server reads a missing value
          // as "unknown" and transcribes, while 0 would be a measurement.
          ...(args.peak != null ? { peak: String(args.peak) } : {}),
          ...(args.speechMs != null
            ? { speech_ms: String(args.speechMs) }
            : {}),
          // Only send what we actually have. An empty string would be
          // parsed as a field the user never consented to supplying.
          ...placeParameters(args.place),
        },
      });
    } catch (error) {
      const detail = error instanceof Error ? error.message : String(error);
      throw new NetworkError(`Upload to ${this.baseUrl} failed. ${detail}`);
    }

    if (result.status < 200 || result.status >= 300) {
      let code: string | undefined;
      let message = `Upload failed (${result.status})`;
      try {
        const body = JSON.parse(result.body);
        code = body?.code;
        message = body?.message ?? message;
      } catch {
        // Non-JSON error body; keep the status-based message.
      }
      throw new ApiError(message, result.status, code);
    }

    return JSON.parse(result.body) as IngestAccepted;
  };

  /**
   * Import a whole recording made elsewhere (a phone call). The server cuts
   * it into pieces and treats it like a recording. No time limit: a long
   * call can take minutes to upload on a phone connection.
   */
  importRecording = async (args: {
    uri: string;
    mimeType: string;
    tz: string;
    startedAt?: string | null;
    /** When the recording ended, if its start is unknown. */
    endedAt?: string | null;
    title?: string | null;
    isCall: boolean;
  }): Promise<SessionSummary> => {
    const url = buildUrl(this.baseUrl, '/sessions/import');
    let result: { status: number; body: string };
    try {
      result = await new File(args.uri).upload(url, {
        httpMethod: 'POST',
        headers: this.authHeaders(),
        uploadType: UploadType.MULTIPART,
        fieldName: 'file',
        mimeType: args.mimeType || 'audio/mp4',
        parameters: {
          tz: args.tz,
          source: args.isCall ? 'call' : 'import',
          ...(args.startedAt ? { started_at: args.startedAt } : {}),
          ...(args.endedAt ? { ended_at: args.endedAt } : {}),
          ...(args.title ? { title: args.title } : {}),
        },
      });
    } catch {
      throw new NetworkError(
        'Can’t reach Audaxity right now. Check your connection and try again.',
      );
    }
    if (result.status < 200 || result.status >= 300) {
      let message = `Import failed (${result.status})`;
      try {
        message = JSON.parse(result.body)?.message ?? message;
      } catch {
        // keep the status message
      }
      throw new ApiError(message, result.status);
    }
    return JSON.parse(result.body) as SessionSummary;
  };

  // --- "how would you feel without it?" ---
  surveyState = () =>
    this.request<{ due: boolean; answer: string | null; active_days: number }>('/account/survey');

  answerSurvey = (answer: 'very' | 'somewhat' | 'not') =>
    this.request<{ due: boolean; answer: string | null; active_days: number }>('/account/survey', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ answer }),
    });

  // --- capture integrity ---
  /** Available at any status, including a failed session: the one call whose
   * job is to report our own failures while things are going wrong. */
  getReceipt = (sessionId: string) =>
    this.request<CaptureReceipt>(`/sessions/${sessionId}/receipt`);

  // --- utterances (phase C) ---
  utterancesForSession = (sessionId: string) =>
    this.request<UtteranceList>(`/utterances/by-session/${sessionId}`);

  /** Say who spoke a line; their voice is learned while the audio is kept. */
  setSpeaker = (utteranceId: string, who: { person_id?: string; me?: boolean }) =>
    this.request<SpeakerResult>(`/utterances/${utteranceId}/speaker`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(who),
    });

  askSuggestions = (sessionId: string) =>
    this.request<string[]>(`/sessions/${sessionId}/ask/suggestions`);

  askConversation = (sessionId: string, question: string) =>
    this.request<ConversationAnswer>(`/sessions/${sessionId}/ask`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ question }),
    });

  // --- account ---
  exportAccount = () => this.request<Record<string, unknown>>('/account/export');

  eraseAccount = (password: string) =>
    this.request<void>('/account/erase', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ password }),
    });

  // --- the day ring ---
  /** `date` is a local YYYY-MM-DD; omit it for today in the user's zone. */
  day = (date?: string | null, tz?: string | null) =>
    this.request<DayRing>('/day', undefined, {
      date: date ?? undefined,
      tz: tz ?? undefined,
    });

  /** Recent days, newest first. Includes empty days deliberately: the gap
   *  is the information. */
  days = (limit = 14, tz?: string | null) =>
    this.request<DaySummaryList>('/day/days', undefined, {
      limit,
      tz: tz ?? undefined,
    });

  /** What was actually said on a day, rather than how much was recorded. */
  dayRecap = (date?: string | null, tz?: string | null) =>
    this.request<DayRecap>('/day/recap', undefined, {
      date: date ?? undefined,
      tz: tz ?? undefined,
    });

  /** One day as a line with a branch per conversation. Today by default. */
  lifeline = (date?: string | null) =>
    this.request<LifelineDay>('/lifeline', undefined, { date: date ?? undefined });

  /** Every day since the first recording, oldest first. */
  life = () => this.request<LifeSpan>('/lifeline/life');

  // --- storage ---
  storageReport = () => this.request<StorageReport>('/storage');

  /** Deletes audio only. Everything derived from it survives. */
  purgeAudio = (olderThanDays: number) =>
    this.request<PurgeResult>('/storage/purge', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ older_than_days: olderThanDays }),
    });

  // --- saved material ---
  /** Idempotent within a day for the same link: re-sharing is one act. */
  saveItem = (body: SaveRequest) =>
    this.request<SavedItemResponse>('/saved', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });

  savedItems = (limit = 50) =>
    this.request<SavedItemList>('/saved', undefined, { limit });

  deleteSavedItem = (id: string) =>
    this.request<void>(`/saved/${id}`, { method: 'DELETE' });

  // --- noticings, review, prep brief ---
  /** Ranked and capped, never filtered: see the backend module docs. */
  noticings = (limit?: number) =>
    this.request<NoticingList>('/noticings', undefined, { limit });

  weeklyReview = (end?: string | null) =>
    this.request<WeeklyReview>('/review/week', undefined, {
      end: end ?? undefined,
    });

  prepBrief = (personId: string) =>
    this.request<PrepBrief>(`/people/${personId}/brief`);

  // --- questions (phase D) ---
  /** Returns the resolved filter AND the evidence. The `verdict` is never
   * silently empty: it says which refusal applied, or that nothing matched. */
  /**
   * One turn of a conversation. Omit `threadId` to start one; pass it to
   * follow up on whatever that thread already narrowed to.
   */
  chat = (body: ChatRequest) =>
    this.request<ChatReply>('/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });

  chatThread = (threadId: string) =>
    this.request<ChatThread>(`/chat/threads/${threadId}`);

  chatThreads = () => this.request<ChatThread[]>('/chat/threads');

  askQuestion = (text: string, limit = 20) =>
    this.request<QuestionAnswer>(
      '/questions',
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text }),
      },
      { limit },
    );

  // --- bi-temporal memory (phase E) ---
  memoryChanges = () => this.request<MemoryChange[]>('/memory/changes');

  memoryHistory = (key: string) =>
    this.request<{ memories: MemoryResponse[]; total: number }>(
      '/memory/history',
      {},
      { key },
    );

  // --- participants ---
  /** `role` defaults to `spoke` server-side; pass `self` to record that
   *  the account holder was the only person present. */
  addParticipant = (
    sessionId: string,
    name: string,
    role?: ParticipationRole,
  ) =>
    this.request<SessionSummary>(`/sessions/${sessionId}/participants`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(role ? { name, role } : { name }),
    });

  removeParticipant = (sessionId: string, personId: string) =>
    this.request<SessionSummary>(
      `/sessions/${sessionId}/participants/${personId}`,
      { method: 'DELETE' },
    );

  // --- people ---
  listPeople = () => this.request<PeopleList>('/people');

  addAlias = (personId: string, alias: string) =>
    this.request<PersonSummary>(`/people/${personId}/aliases`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ alias }),
    });

  updatePerson = (
    personId: string,
    patch: { name?: string; is_self?: boolean },
  ) =>
    this.request<PersonSummary>(`/people/${personId}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch),
    });

  mergePeople = (personId: string, otherId: string) =>
    this.request<PersonSummary>(`/people/${personId}/merge`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ other_id: otherId }),
    });

  deletePerson = (personId: string) =>
    this.request<void>(`/people/${personId}`, { method: 'DELETE' });

  // --- who you are: routines and the cited profile ---
  profile = () => this.request<ProfileView>('/profile');

  /** Totals, a year of days and milestones, in the phone's own time. */
  standing = (tz: string) => this.request<Standing>('/profile/standing', undefined, { tz });

  refreshProfile = () =>
    this.request<ProfileReport>('/profile/refresh', { method: 'POST' });

  /** Something they say about themselves, kept word for word. */
  tellProfile = (section: ProfileSection, text: string) =>
    this.request<ProfileLine>('/profile/lines', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ section, text }),
    });

  /** Off deletes the worries and moods already kept. */
  keepFeelings = (keep: boolean) =>
    this.request<{ keep: boolean }>('/profile/feelings', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ keep }),
    });

  confirmProfileLine = (lineId: string) =>
    this.request<ProfileLine>(`/profile/lines/${lineId}/confirm`, {
      method: 'POST',
    });

  removeProfileLine = (lineId: string) =>
    this.request<ProfileLine>(`/profile/lines/${lineId}/remove`, {
      method: 'POST',
    });

  // --- open loops ---
  openLoops = () => this.request<OpenLoopLedger>('/tasks/open-loops');

  // --- owner voice enrolment ---
  voiceStatus = () => this.request<VoiceStatus>('/voice/status');

  voiceForget = () => this.request<void>('/voice', { method: 'DELETE' });

  /**
   * Enrol the account holder's voice from several clips, in ONE request.
   *
   * Deliberately not an accumulating upload: a half-finished enrolment
   * sitting on the server is voice audio kept for no operational reason.
   * `expo-file-system`'s uploader handles one file per call, so this posts a
   * hand-built multipart body instead.
   */
  voiceEnrol = async (
    clips: { uri: string; durationS: number; mimeType?: string }[],
  ): Promise<VoiceStatus> => {
    const form = new FormData();
    for (const [index, clip] of clips.entries()) {
      await attach(form, 'files', clip.uri, `clip${index}.m4a`, clip.mimeType);
    }
    form.append(
      'durations',
      clips.map((clip) => String(clip.durationS)).join(','),
    );

    // No Content-Type header: it must carry the generated multipart
    // boundary, which only fetch knows.
    return this.request<VoiceStatus>('/voice/enrol', {
      method: 'POST',
      body: form,
    });
  };

  /** One more recording added to the voice already set up. */
  voiceSample = async (clip: { uri: string; durationS: number }) => {
    const form = new FormData();
    await attach(form, 'file', clip.uri, 'sample.m4a');
    form.append('duration', String(clip.durationS));
    return this.request<VoiceStatus>('/voice/sample', { method: 'POST', body: form });
  };

  // --- memory ---
  listMemories = (kind?: MemoryKind, conflictsOnly = false) =>
    this.request<{ memories: MemoryResponse[]; total: number }>(
      '/memory',
      {},
      { kind, conflicts_only: conflictsOnly || undefined },
    );

  searchMemories = (q: string) =>
    this.request<{ results: MemoryResponse[]; total: number }>(
      '/memory/search',
      {},
      { q },
    );

  deleteMemory = (id: string) =>
    this.request<void>(`/memory/${id}`, { method: 'DELETE' });

  /** Settle a contradiction: this version is the one that is true. The
   *  others are closed, not deleted, so the history still reads. */
  resolveMemoryConflict = (id: string) =>
    this.request<MemoryResponse>(`/memory/${id}/resolve`, { method: 'POST' });

  /** Rewrite a fact that was recorded wrongly. Returns the new version;
   *  the original stays readable and is marked as replaced. */
  correctMemory = (id: string, content: string, name?: string) =>
    this.request<MemoryResponse>(`/memory/${id}/correct`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ content, name: name ?? null }),
    });

  // --- tasks ---
  listTasks = (status?: TaskStatus, overdue = false) =>
    this.request<{ tasks: TaskResponse[]; total: number }>('/tasks', {}, {
      status,
      overdue: overdue || undefined,
    });

  getTask = (id: string) => this.request<TaskResponse>(`/tasks/${id}`);

  createTask = (task: NewTask) =>
    this.request<TaskResponse>('/tasks', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(task),
    });

  updateTask = (id: string, patch: Record<string, unknown>) =>
    this.request<TaskResponse>(`/tasks/${id}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch),
    });

  // --- actions ---
  listPendingActions = () =>
    this.request<{
      actions: ActionResponse[];
      total: number;
      needs_clarification_count: number;
    }>('/actions/pending');

  listActions = (status?: ActionStatus) =>
    this.request<{ actions: ActionResponse[]; total: number }>('/actions', {}, { status });

  /** A message asking to move something, for the user to read and send. */
  askAnotherTime = (
    what: { action_id: string } | { task_id: string },
    times: { date: string; time: string }[],
  ) =>
    this.request<ActionResponse>('/actions/another-time', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...what, times }),
    });

  /** Approved out loud, and for this phone to set. */
  toCarryOut = async () =>
    (await this.request<{ actions: ActionResponse[] }>('/actions/to-carry-out')).actions;

  /** True for one caller only. `again` when the user says it was not set. */
  claimAction = async (id: string, again = false) =>
    (
      await this.request<{ yours: boolean }>(`/actions/${id}/claim`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ again }),
      })
    ).yours;

  actionCarried = (id: string, result: string) =>
    this.request<ActionResponse>(`/actions/${id}/carried`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ result: result.slice(0, 1000) }),
    });

  approveAction = (id: string) =>
    this.request<ActionResponse>(`/actions/${id}/approve`, { method: 'POST' });

  getAction = (id: string) => this.request<ActionResponse>(`/actions/${id}`);

  /** A reminder that was set and has no task behind it, as Live makes. */
  removeAction = (id: string) =>
    this.request<ActionResponse>(`/actions/${id}/remove`, { method: 'POST' });

  rejectAction = (id: string, reason?: string) =>
    this.request<ActionResponse>(`/actions/${id}/reject`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ reason }),
    });

  editAction = (
    id: string,
    patch: {
      title?: string;
      date?: string;
      time?: string;
      type?: ActionType;
      message?: string;
    },
  ) =>
    this.request<ActionResponse>(`/actions/${id}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch),
    });

  // --- feedback ---
  sendFeedback = (body: FeedbackRequest) =>
    this.request<{ id: string; learnt: Preference[] }>('/feedback', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });

  preferences = () =>
    this.request<{ preferences: Preference[] }>('/feedback/preferences');

  forgetPreference = (id: string) =>
    this.request<void>(`/feedback/preferences/${id}`, { method: 'DELETE' });

  // --- ask ---
  ask = (question: string, tz: string) =>
    this.request<AskResult>('/ask', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ question, tz, limit: 8, can: ['plan'] }),
    });

  /** Ask aloud. The clip is transcribed and answered on the server, then
   *  discarded there: a question is not a conversation to remember. */
  askByVoice = async (uri: string, tz: string, mimeType = 'audio/m4a') => {
    const form = new FormData();
    await attach(form, 'file', uri, 'question.m4a', mimeType);
    form.append('tz', tz);
    form.append('can', 'plan');
    return this.request<VoiceAskResult>('/ask/voice', {
      method: 'POST',
      body: form,
    });
  };

  // --- speech ---
  /** Have one part of an answer spoken; the audio is then streamed from
   *  `speechSource(id)`. The text goes in the body, never in a URL. */
  speak = (text: string) =>
    this.request<SpeakResponse>('/speech', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text }),
    });

  speechSource = (id: string) => ({
    uri: buildUrl(this.baseUrl, `/speech/${encodeURIComponent(id)}`),
    headers: this.authHeaders(),
  });
}
