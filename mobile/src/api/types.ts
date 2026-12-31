/**
 * Types mirroring the backend's v1 DTOs.
 *
 * Field names are snake_case because that is what the API returns; converting
 * them would add a translation layer whose only job is to drift.
 */

import type { PlanAsk } from '@/plan/say';

export type SessionStatus =
  | 'open'
  | 'queued'
  | 'transcribing'
  | 'transcribed'
  | 'analyzing'
  | 'analyzed'
  | 'analyzed_degraded'
  | 'memory_written'
  | 'actions_proposed'
  | 'ready'
  | 'failed';

export type SpeechAct =
  | 'commitment'
  | 'assignment'
  | 'suggestion'
  | 'decision'
  | 'requirement'
  | 'question'
  | 'discussion';

export type DateResolution = 'confident' | 'ambiguous' | 'none';

export interface SessionSummary {
  id: string;
  user_id: string;
  status: SessionStatus;
  tz: string;
  title: string | null;
  started_at: string;
  closed_at: string | null;
  duration_s: number;
  segment_count: number;
  language: string | null;
  updated_at: string;
  failed_stage?: string | null;
  error?: string | null;
  /** Where it happened, busiest first. Empty when capture is off. */
  places?: SessionPlace[];
  /** Who the user said was here. Presence, not authorship. */
  participants?: Participation[];
  /** Hidden from everything but the private list. */
  private?: boolean;
}

export interface TranscriptSpan {
  start_s: number;
  end_s: number;
  text: string;
}

export interface SegmentTranscript {
  segment_id: string;
  seq: number;
  started_at: string;
  duration_s: number;
  status: string;
  text: string | null;
  language: string | null;
  spans: TranscriptSpan[];
  error?: string | null;
  place?: CoarsePlace | null;
}

export interface TranscriptResponse {
  session_id: string;
  status: SessionStatus;
  language: string | null;
  transcript: string | null;
  segments: SegmentTranscript[];
}

export interface DueDate {
  raw: string | null;
  date: string | null;
  time: string | null;
  resolution: DateResolution;
}

export interface AnalysisItem {
  title: string;
  act: SpeechAct;
  owner: string;
  source_quote: string;
  due: DueDate;
  project: string | null;
  confidence: number;
  supersedes: string | null;
}

export type RecordingKind = 'conversation' | 'meeting' | 'learning';

export interface Note {
  heading: string;
  points: string[];
  /** Words from the transcript the note rests on; empty when none could
   * be found. */
  quote: string;
}

export interface AnalysisResponse {
  session_id: string;
  title: string;
  summary: string;
  participants: { name: string; speaking: boolean }[];
  projects: string[];
  topics: string[];
  items: AnalysisItem[];
  /** conversation, meeting, or learning (a lecture, talk, podcast, video).
   * Older analyses have no kind. */
  kind?: RecordingKind;
  /** The recording's content as topics and short points. */
  notes?: Note[];
  actionable_count: number;
  needs_clarification_count: number;
  dropped: { title: string; reason: string; source_quote: string | null }[];
  degraded: boolean;
  degraded_reason: string | null;
  provider: string;
  model: string;
  repair_attempted: boolean;
}

export type MemoryKind = 'person' | 'project' | 'fact' | 'preference';

export interface MemoryResponse {
  /** Bi-temporal validity (phase E). `is_current` is the one that
   * matters: whether this is the version still believed. */
  observed_at?: string | null;
  valid_from?: string | null;
  valid_to?: string | null;
  superseded_by?: string | null;
  is_current?: boolean;
  id: string;
  kind: MemoryKind;
  name: string;
  content: string;
  attributes: Record<string, string>;
  confidence: number;
  mention_count: number;
  first_seen: string | null;
  last_seen: string | null;
  source_session_ids: string[];
  source_quotes: string[];
  conflicts_with: string[];
  has_conflict: boolean;
  is_cross_conversation: boolean;
  score?: number | null;
  matched_terms?: string[] | null;
  /** Set when a person corrected this row, so the app can say a human
   *  decided rather than presenting it as the pipeline's conclusion. */
  corrected_at?: string | null;
  correction?: 'kept' | 'rejected' | 'edited' | null;
}

/** One thing that happened, with the words that justify it. */
export interface RecapMoment {
  session_id: string;
  when: string;
  title: string;
  owner: string;
  act: string;
  quote: string;
  due: string | null;
}

/** A day in content rather than coverage. */
export interface DayRecap {
  date: string;
  tz: string;
  conversations: number;
  people: string[];
  places: string[];
  recorded_s: number;
  talk_s: number;
  commitments: RecapMoment[];
  /** Other people's promises. Absent from older servers. */
  promised?: RecapMoment[];
  decisions: RecapMoment[];
  asks: RecapMoment[];
  still_open: string[];
}

export type TaskStatus = 'pending' | 'done' | 'cancelled';

/**
 * Why we believe a task's owner.
 *
 * Shown, never just stored. An attribution the user cannot interrogate is
 * one they have to take on trust, and who committed to what is the claim
 * this whole product rests on.
 */
export type OwnerEvidence =
  /** The model named somebody outright. */
  | 'named'
  /** "we", "us", "let's". */
  | 'group'
  /** The speaker took it on, and the user said nobody else was there. */
  | 'stated_alone'
  /** The speaker took it on, and no second speaker was detected. */
  | 'sole_speaker'
  | 'voice'
  /** Somebody said "I will" and more than one person could have. Ask. */
  | 'unresolved_speaker'
  | 'unknown';

export interface TaskResponse {
  id: string;
  title: string;
  owner: string;
  act: SpeechAct;
  status: TaskStatus;
  project: string | null;
  tz: string;
  due_date: string | null;
  due_time: string | null;
  due_raw: string | null;
  due_resolution: DateResolution;
  needs_clarification: boolean;
  is_overdue: boolean;
  source_session_ids: string[];
  source_quotes: string[];
  edited: boolean;
  completed_at: string | null;
  /** Marked by the user; sorts first. */
  important?: boolean;
  owner_evidence: OwnerEvidence;
  /** Non-empty only for `unresolved_speaker`: who it could have been. */
  owner_candidates: string[];
  /** Whose it is. Absent from an older server. */
  side?: 'mine' | 'shared' | 'theirs' | 'unattributed';
  /** Whose words it came from, when that was heard. `self` is the user. */
  said_by?: string | null;
  /** Minutes, when the user said how long. Absent from an older server. */
  duration_min?: number | null;
  by_hand?: boolean;
}

/** A task typed in by the user. `id` makes pressing Add twice add one. */
export interface NewTask {
  id: string;
  title: string;
  tz: string;
  due_date?: string;
  due_time?: string;
  duration_min?: number;
}

export type ActionType = 'reminder' | 'calendar_event' | 'task' | 'email_draft' | 'message';
export type ActionStatus =
  | 'proposed'
  | 'approved'
  | 'executing'
  | 'executed'
  | 'rejected'
  | 'failed';

export interface ActionResponse {
  id: string;
  type: ActionType;
  title: string;
  status: ActionStatus;
  reason: string;
  payload: Record<string, string>;
  project: string | null;
  needs_clarification: boolean;
  source_session_id: string;
  source_quote: string;
  task_id: string | null;
  edited: boolean;
  decided_at: string | null;
  executed_at: string | null;
  rejection_reason: string | null;
  execution_result: string | null;
  history: { at: string; event: string; detail: string | null }[];
  /** Approved out loud: has a phone set it? `claimed` = began, never said. */
  carry?: 'none' | 'waiting' | 'claimed' | 'done';
  carry_result?: string | null;
}

/** The privacy lock, as the server sees it. */
export interface LockStatus {
  enabled: boolean;
  unlocked: boolean;
  after_seconds: number;
  /** This phone's fingerprint is set up. */
  biometric: boolean;
  pin_off: boolean;
  wait_seconds: number;
  /** Wrong tries since it was last opened. */
  failed_since: number;
  private_conversations: number;
}

export type FeedbackTarget = 'answer' | 'draft';
export type Rating = 'up' | 'down';
export type FeedbackReason =
  | 'wrong'
  | 'too_long'
  | 'too_short'
  | 'too_vague'
  | 'too_formal'
  | 'too_casual';

export interface FeedbackRequest {
  /** Sent back to change a rating already given. */
  id?: string | null;
  target: FeedbackTarget;
  target_id?: string;
  rating: Rating;
  reasons: FeedbackReason[];
  note: string;
}

/** One standing instruction learnt from feedback. */
export interface Preference {
  id: string;
  scope: FeedbackTarget;
  key: string;
  text: string;
}

export interface AskSource {
  label: number;
  kind: 'conversation' | 'memory' | 'task' | 'experience' | 'routine' | 'profile';
  id: string;
  session_id: string | null;
  title: string;
  occurred_at: string | null;
  quotes: string[];
}

export interface AskResult {
  question: string;
  answer: string;
  grounded: boolean;
  confident: boolean;
  sources: AskSource[];
  retrieved_count: number;
  dropped_citations: number[];
  provider: string;
  model: string;
  degraded: boolean;
  degraded_reason: string | null;
  /** 'advice' answers "should I ...?" from the user's own precedents. */
  mode?: 'answer' | 'advice';
  /** Advice only: nothing in their history was a real precedent. */
  no_precedent?: boolean;
  /** Quoted words no source contains; the answer is then not confident. */
  unverified_quotes?: string[];
  /** The answer cut at sentences into parts of at most 200 characters,
   *  each spoken by one POST /speech. */
  speech_parts?: string[];
  /** "Am I free Thursday at 4?": the server says which time was meant and the
   *  phone, which has the calendar, writes the answer (`plan/look.ts`). */
  plan?: PlanAsk | null;
}

/** A question asked aloud: what was heard, and the answer. */
export interface VoiceAskResult {
  transcript: string;
  language: string | null;
  transcribed_by: string;
  result: AskResult;
}

export interface SpeakResponse {
  id: string;
  provider: string;
  model: string;
  voice: string;
  bytes: number;
}

export interface HealthResponse {
  status: string;
  app_env: string;
  transcription_provider: string;
  transcription_ready: boolean;
  transcription_detail: string;
  llm_provider: string;
  llm_ready: boolean;
  llm_detail: string;
  pipeline_pending_jobs: number;
}

export interface IngestAccepted {
  segment_id: string;
  session_id: string;
  status: string;
  duplicate: boolean;
}

// --- capture integrity (phase 11) ---

export interface TimelineGap {
  start_s: number;
  end_s: number;
  at: string;
  duration_s: number;
}

export interface SuppressedSpan {
  quote: string;
  reason: string;
}

/**
 * What was captured for a session, and what was not.
 *
 * The three numbers that matter are deliberately separate, because a
 * progress bar would flatten them: `captured_s` is audio we hold, `gap_s` is
 * time nothing covers (our failure), and `silent_s` is audio with no speech
 * in it (a quiet room). A gap and a silence look identical on a timeline and
 * mean opposite things.
 */
export interface CaptureReceipt {
  session_id: string;
  status: SessionStatus;
  segments_total: number;
  segments_transcribed: number;
  segments_failed: number;
  segments_pending: number;
  wall_clock_s: number;
  captured_s: number;
  silent_s: number;
  gaps: TimelineGap[];
  suppressed: SuppressedSpan[];
  dropped_other: number;
  analysis_present: boolean;
  analysis_degraded: boolean;
  analysis_degraded_reason: string | null;
  /** Derived server-side so the client cannot drift from it. */
  gap_s: number;
  coverage: number;
  is_complete: boolean;
  headline: string;
}

// --- open loops (phase 11) ---

export type LoopSide = 'mine' | 'theirs' | 'shared' | 'unattributed';

export interface OpenLoop {
  task_id: string;
  title: string;
  side: LoopSide;
  act: SpeechAct;
  counterparty: string | null;
  project: string | null;
  opened_at: string;
  last_mentioned_at: string;
  mention_sessions: number;
  quote: string | null;
  due_date: string | null;
  due_resolution: DateResolution;
  is_overdue: boolean;
  days_open: number;
  raised_again: boolean;
  /** Old and never mentioned again. A fact about our records, not about the
   * person - the wording shown to the user must not imply they forgot. */
  gone_quiet: boolean;
}

export interface OpenLoopLedger {
  owed_by_me: OpenLoop[];
  owed_to_me: OpenLoop[];
  shared: OpenLoop[];
  /** No clear owner. Surfaced, never silently assigned to the user. */
  unattributed: OpenLoop[];
  total: number;
  quiet_count: number;
  overdue_count: number;
}

// --- owner voice enrolment (phase 11) ---

export type SpeakerVerdict = 'owner' | 'other' | 'uncertain' | 'not_enrolled';

export interface VoiceStatus {
  enrolled: boolean;
  clip_count: number;
  total_seconds: number;
  enrolled_at: string | null;
  model_id: string | null;
  provider_ready: boolean;
  /** False while no real speaker model is wired up. */
  verification_trustworthy: boolean;
  detail: string;
  others_enrolled: number;
  quality?: '' | 'strong' | 'fair' | 'weak';
  /** What would make it better, in one sentence. */
  advice?: string;
}

export interface SpeakerMatch {
  verdict: SpeakerVerdict;
  similarity: number | null;
  model_id: string | null;
  detail: string;
  trustworthy: boolean;
}

// --- coarse place (memory phase A) ---

/**
 * Roughly where a recording happened. Never precisely: coordinates are
 * rounded to ~110m on the device and again on the server.
 *
 * Show `label`/`locality`, never the coordinates - they are an index, not an
 * answer. Nobody asks what they said at 28.524, 77.186.
 */
export interface CoarsePlace {
  lat: number | null;
  lon: number | null;
  label: string | null;
  locality: string | null;
  region: string | null;
  country: string | null;
  source: string;
  reported_accuracy_m: number | null;
  captured_at: string | null;
}

export interface SessionPlace {
  place: CoarsePlace;
  seconds: number;
  segment_count: number;
}

/** The name to show for a place, or a neutral fallback. Never coordinates. */
export function placeName(place: CoarsePlace): string {
  return (
    place.label ??
    place.locality ??
    place.region ??
    place.country ??
    'an unnamed place'
  );
}

// --- people (memory phase B) ---

export interface PersonSummary {
  id: string;
  canonical_name: string;
  aliases: string[];
  /** The account holder. Set by the user, never inferred from a name. */
  is_self: boolean;
  mention_count: number;
  session_count: number;
  first_seen: string | null;
  last_seen: string | null;
  has_voiceprint: boolean;
}

/**
 * Two people who might be one.
 *
 * Offered, never applied: a wrong merge silently reassigns someone's
 * commitments and is close to impossible to notice afterwards, while an
 * unmerged duplicate is visible and one tap to fix.
 */
export interface MergeSuggestion {
  primary_id: string;
  primary_name: string;
  other_id: string;
  other_name: string;
  similarity: number;
  /** Appearing in one conversation is evidence AGAINST a merge. */
  shared_sessions: number;
  reason: string;
}

export interface PeopleList {
  people: PersonSummary[];
  suggestions: MergeSuggestion[];
}

// --- utterances (memory phase C) ---

export interface UtteranceRow {
  id: string;
  session_id: string;
  segment_id: string;
  seq: number;
  text: string;
  started_at: string;
  ended_at: string;
  offset_start_s: number;
  offset_end_s: number;
  duration_s: number;
  /** A name, never coordinates. */
  place_name: string | null;
  /** "self", a person id, "other", or null when the voice could not be told. */
  speaker_person_id: string | null;
  /** "You", a person's name, "Someone else", or null. */
  speaker_name?: string | null;
  act: SpeechAct | null;
  item_owner: string | null;
  item_title: string | null;
  project: string | null;
}

export interface UtteranceList {
  utterances: UtteranceRow[];
  total: number;
}

// --- questions (memory phase D) ---

export type QuestionKind =
  | 'point_lookup'
  | 'temporal'
  | 'relationship'
  | 'aggregation'
  | 'existence'
  | 'unknown';

export interface ClarificationOption {
  value: string;
  label: string;
  detail: string;
}

/**
 * What could not be resolved, and the choices.
 *
 * Showing this is the point: "which Pulkit do you mean?" is a better answer
 * than a confident wrong one, and a guessed constraint returns real sentences
 * from the wrong moment — which reads as an answer rather than a mistake.
 */
export interface Clarification {
  kind: 'person' | 'time' | 'place';
  question: string;
  phrase: string;
  options: ClarificationOption[];
}

export interface ResolvedQuestion {
  text: string;
  kind: QuestionKind;
  person_ids: string[];
  person_names: string[];
  about_self: boolean;
  time_range: { start: string; end: string; label: string } | null;
  time_phrase: string | null;
  place: string | null;
  acts: SpeechAct[];
  actionable_only: boolean;
  terms: string[];
  clarifications: Clarification[];
}

export interface QuestionAnswer {
  resolved: ResolvedQuestion;
  total: number;
  utterances: UtteranceRow[];
  /** Never silently empty: says which refusal or that nothing matched. */
  verdict: string;
}

// --- chat (multi-turn retrieval) ---

/**
 * Where a filter came from. `inherited` is the important one: it means the
 * search is still narrowed by something the user said several turns ago
 * and has stopped thinking about.
 */
export type FilterOrigin = 'said' | 'inherited';

export interface ActiveFilter {
  /** people | time | place | acts | text - stable, for the drop request. */
  dimension: string;
  label: string;
  origin: FilterOrigin;
  value: string;
}

export interface ChatTurn {
  id: string;
  role: 'user' | 'assistant';
  text: string;
  resolved: ResolvedQuestion | null;
  sources: AskSource[];
  filters: ActiveFilter[];
  clarification: Clarification | null;
  utterances: UtteranceRow[];
  total: number;
  dropped_citations: number[];
}

export interface ChatThread {
  id: string;
  user_id: string;
  title: string;
  turns: ChatTurn[];
  state: ResolvedQuestion | null;
}

export interface ChatReply {
  thread_id: string;
  turn: ChatTurn;
  title: string;
}

export interface ChatRequest {
  text: string;
  thread_id?: string | null;
  /** Dimensions to stop filtering by, from a chip the user removed. */
  drop?: string[];
  reset?: boolean;
  /**
   * An exact window, from dragging an arc of the day ring.
   *
   * Both ends or neither: half a window is an open-ended search, not a
   * narrower one, and the server ignores it rather than guessing. Together
   * they replace whatever the words resolved to, and the chip reads as
   * `said` - because the user did say it, with their thumb.
   */
  since?: string;
  until?: string;
  /** What to write on the chip, e.g. "Thu 2-4pm". */
  time_label?: string;
}

// --- the day ring ---

/**
 * One sentence, placed on the dial. Carries its own id so a tap can land on
 * the sentence rather than the top of the conversation.
 */
export interface DayMoment {
  utterance_id: string;
  at_min: number;
  text: string;
  act: SpeechAct | null;
}

/**
 * One continuous stretch of recording at one place.
 *
 * Not one per session: a conversation that moved from the office to a cafe
 * is two arcs, because "where was I at four" is the question being asked.
 * A gap between arcs is a real gap - the phone discards quiet audio, and on
 * this hardware the OS sometimes freezes the app outright, which the user
 * needs to see rather than have smoothed over.
 */
export interface DayArc {
  session_id: string;
  /** Minutes from LOCAL midnight, 0-1440. */
  start_min: number;
  end_min: number;
  /** The stretch ran past the edge of this day and was clipped. */
  continues_before: boolean;
  continues_after: boolean;
  status: SessionStatus;
  title: string | null;
  /** `null` when place capture was off or there was no fix. Never guessed. */
  place_name: string | null;
  /** Stable identity of that place. Colour by this, never by the name: every
   *  un-geocoded fix shares the name "an unnamed place". */
  place_key: string;
  people: string[];
  /** Talked about, not present. A different question from `people`. */
  mentioned: string[];
  wall_s: number;
  talk_s: number;
  /** talk_s / wall_s. Drawn as thickness. Not a confidence score. */
  density: number;
  /** Seconds of this stretch that actually had a location fix. */
  place_known_s: number;
  utterance_count: number;
  act_counts: Record<string, number>;
  highlights: DayMoment[];
}

export interface DayPlace {
  key: string;
  name: string;
  minutes: number;
  arc_count: number;
}

export interface DayPerson {
  person_id: string;
  name: string;
  minutes: number;
  arc_count: number;
  /** False when they were only talked about, never in the room. */
  present: boolean;
}

/** Something lined up for this day: the forward half of the dial. */
export interface DayPlan {
  task_id: string;
  title: string;
  /** `null` for a commitment due today with no time of day. */
  at_min: number | null;
  owner: string | null;
  /** False when a time was extracted but not pinned down. Never placed
   *  silently: a dawn alarm for an evening interview is the failure case. */
  confident: boolean;
  done: boolean;
}

export interface DayRing {
  date: string;
  tz: string;
  is_today: boolean;
  /** Minutes from local midnight, only when `is_today`. */
  now_min: number | null;
  arcs: DayArc[];
  places: DayPlace[];
  people: DayPerson[];
  plans: DayPlan[];
  recorded_s: number;
  talk_s: number;
  session_count: number;
  /** `null` on an empty day - minute zero is midnight, not "no data". */
  first_min: number | null;
  last_min: number | null;
}

export interface DaySummary {
  date: string;
  recorded_s: number;
  talk_s: number;
  session_count: number;
  place_names: string[];
}

export interface DaySummaryList {
  days: DaySummary[];
}

// --- storage ---

export interface StorageReport {
  audio_bytes: number;
  audio_files: number;
  /** `null` when nothing is stored — a real state, not a zero date. */
  oldest_recording: string | null;
  newest_recording: string | null;
  /** What a purge at each cutoff would free, keyed by days as a string. */
  freeable_bytes: Record<string, number>;
  generated_at: string | null;
}

export interface PurgeResult {
  segments_affected: number;
  bytes_freed: number;
  /** What "older than" resolved to, so the UI can say what went. */
  cutoff: string | null;
}

// --- saved material ---

/**
 * What you put into memory rather than said into it.
 *
 * Kept apart from utterances on purpose: every citation in this product
 * rests on the utterance index meaning "what was said", and a link
 * somebody sent you is not speech.
 */
export type SavedKind = 'link' | 'text';

export interface SavedItemResponse {
  id: string;
  kind: SavedKind;
  /** Exactly what arrived, unedited. The equivalent of a source quote. */
  text: string;
  url: string | null;
  /** The sharing app's subject — a page title, for a browser. */
  title: string | null;
  source_app: string | null;
  saved_at: string;
  note: string;
  /** One line for a list: the title if there is one, else the text. */
  headline: string;
}

export interface SavedItemList {
  items: SavedItemResponse[];
  total: number;
}

export interface SaveRequest {
  text: string;
  title?: string | null;
  source_app?: string | null;
  note?: string;
  /** Lets a share queued offline land on the day it happened. */
  saved_at?: string;
}

// --- noticings, review, prep brief ---

/**
 * What sort of thing was noticed.
 *
 * These are statements about the RECORDS, never about the person. "You
 * have not mentioned this since the 20th" is something the app can know
 * and the user can check; "you forgot" is neither.
 */
export type NoticingKind =
  | 'stale_commitment'
  | 'due_soon'
  | 'unanswered_ask'
  | 'drifting'
  | 'going_quiet';

export interface Noticing {
  kind: NoticingKind;
  title: string;
  detail: string;
  /** Ranking score, exposed so the ordering is inspectable. */
  score: number;
  task_id: string | null;
  person_id: string | null;
  person_name: string | null;
  /** Verbatim. A noticing with no evidence is not shown at all. */
  quotes: string[];
  due_date: string | null;
  days_quiet: number;
  /** What could be done. Never performed automatically. */
  suggestion: string;
}

export interface NoticingList {
  noticings: Noticing[];
  /**
   * How many candidates there were before the cap. The list is ranked and
   * capped rather than filtered, so this is how the app stays honest
   * about what it is not showing.
   */
  considered: number;
  generated_at: string | null;
}

export interface DayLine {
  date: string;
  recorded_s: number;
  talk_s: number;
  conversations: number;
}

export interface WeeklyReview {
  start: string;
  end: string;
  tz: string;
  days: DayLine[];
  recorded_s: number;
  talk_s: number;
  conversations: number;
  days_with_anything: number;
  made: number;
  completed: number;
  still_open: number;
  overdue: number;
  people: string[];
  places: string[];
  busiest_day: string | null;
  /** Said when coverage is poor: every number above is only as good as
   *  what actually reached the server. */
  caveat: string;
}

export interface PrepBrief {
  person_id: string;
  name: string;
  last_seen: string | null;
  conversations: number;
  they_owe: Noticing[];
  you_owe: Noticing[];
  together: Noticing[];
  recent: string[];
}

// --- bi-temporal memory (phase E) ---

export interface MemoryChange {
  key: string;
  name: string;
  change_count: number;
  current: MemoryResponse | null;
}

// --- participants ---

export type ParticipationRole = 'spoke' | 'mentioned' | 'self';

export interface Participation {
  person_id: string;
  name: string;
  role: ParticipationRole;
  /** "user" when the user said so — the only certain evidence. */
  source: string;
  added_at: string;
}

// --- P6: routines and the cited profile ---

export interface ProfileEvidence {
  session_id: string;
  utterance_id: string;
  text: string;
  said_at: string;
  /** Typed to the assistant: `session_id` is a chat, not a conversation. */
  typed?: boolean;
}

export type ProfileSection =
  | 'decisions'
  | 'how you decide'
  | 'what matters to you'
  | 'what you want'
  | 'what you like'
  | "what you don't like"
  | 'habits'
  | 'preferences'
  | 'people'
  | 'work'
  | 'rhythms'
  | 'good to know'
  | 'on your mind'
  | 'how you have been';

export interface ProfileLine {
  id: string;
  section: ProfileSection;
  text: string;
  /** Their own words, from the transcript, when the line is something they said. */
  quote: string | null;
  evidence: ProfileEvidence[];
  experience_ids: string[];
  routine_ids: string[];
  /** Distinct conversations behind it; one is tentative. */
  support: number;
  basis: 'decided' | 'proposed' | string;
  retired_reason: string | null;
  /** Written by the person on their own page. */
  told?: boolean;
  /** Nobody else spoke, but the voice was not known: probably theirs. */
  unsure?: boolean;
}

export interface Routine {
  id: string;
  people: string[];
  place: string | null;
  weekday: number | null;
  hour: number | null;
  occurrences: number;
  first_seen: string;
  last_seen: string;
  next_expected: string | null;
  status: 'active' | 'lapsed';
  description: string;
  session_ids: string[];
}

export interface ProfileView {
  lines: ProfileLine[];
  routines: Routine[];
  /** Are worries and moods kept? Absent from an older server. */
  feelings?: boolean;
}

export interface ProfileReport {
  routines: number;
  routines_active: number;
  called_model: boolean;
  added: number;
  updated: number;
  /** Lines known to be the user's. Absent from a server before 2027. */
  own_lines?: number;
  unchanged?: boolean;
  error: string | null;
}

// --- the Lifeline ------------------------------------------------------------

export interface LifelineItem {
  act: string;
  title: string;
  quote: string;
}

export interface LifelineBranch {
  session_id: string;
  title: string | null;
  start: string;
  end: string;
  live: boolean;
  status: string;
  people: string[];
  place: string | null;
  talk_s: number;
  items: LifelineItem[];
}

export interface LifelineDay {
  date: string;
  tz: string;
  is_today: boolean;
  now: string | null;
  branches: LifelineBranch[];
  gaps: { start: string; end: string }[];
  talks: number;
  talk_s: number;
  promises: number;
  decisions: number;
  asks: number;
  people: string[];
}

export interface LifeDay {
  date: string;
  talks: number;
  talk_s: number;
  promises: number;
}

export interface LifeSpan {
  first: string | null;
  days: LifeDay[];
}

export type CardColor = 'lilac' | 'mint' | 'butter' | 'pink' | 'sky' | 'peach';

/** One day something happened. Days with nothing are not sent. */
export interface StandingDay {
  date: string;
  talks: number;
  done: number;
  approved: number;
  asked: number;
}

export interface Milestone {
  key: string;
  /** What it counts: two about talks share this. */
  of: string;
  title: string;
  have: number;
  need: number;
  reached: boolean;
}

/** Everything on the profile page. Counts only, never anything said. */
export interface Standing {
  display_name: string;
  card_color: CardColor;
  since: string;
  today: string;
  /** The Monday the year of squares starts on. */
  grid_from: string;
  talks: number;
  talk_s: number;
  words: number;
  people: number;
  done: number;
  approved: number;
  asked: number;
  active_days: number;
  talks_mostly: 'morning' | 'afternoon' | 'evening' | 'night' | null;
  days: StandingDay[];
  milestones: Milestone[];
}

export interface ConversationAnswer {
  question: string;
  answer: string;
  provider: string;
  ok: boolean;
}

export interface SpeakerResult {
  utterance: UtteranceRow;
  learned: boolean;
  detail: string;
  /** Lines relabelled: more than one when the whole voice was named. */
  lines?: number;
}
