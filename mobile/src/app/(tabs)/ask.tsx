/**
 * Ask: one place to put a question to your own memory.
 *
 * The page is the empty state of a conversation. Touch the question box and
 * the greeting lifts away, the same box travels to the bottom, and the rest
 * of the screen becomes the conversation. It is never swapped for another
 * box, so what you typed, the cursor and the keyboard stay put.
 *
 * ## Two modes, because there are two kinds of search behind them
 *
 * - **Ask** (`POST /ask`) searches by meaning across everything Audaxity
 *   keeps (conversations, memories, tasks, routines) and writes an answer
 *   with numbered sources. It can also advise from your own precedents, and
 *   take a spoken question. Each question stands alone.
 * - **Recall** (`POST /chat`) turns the question into a filter (who, when,
 *   where, what kind of thing was said), finds the exact sentences, and
 *   keeps that filter for the follow-up. Threads are saved on the server.
 *
 * The old separate Recall screen (`POST /questions`) ran the same parser and
 * the same sentence search as Recall mode, without follow-ups; everything it
 * showed (the filter, the sentences, the verdict) is in every Recall answer
 * here, under "Search details" and "Show the sentences".
 *
 * The filter in force is drawn above the box on every Recall turn, and a
 * filter carried over from an earlier question looks different from one
 * just said: a narrowed search that reads as a full one is the app
 * inventing scope, which is as wrong as inventing a fact.
 */

import {
  AudioModule,
  RecordingPresets,
  useAudioRecorder,
  useAudioRecorderState,
} from 'expo-audio';
import { useIsFocused, useLocalSearchParams, useNavigation, useRouter } from 'expo-router';
import type React from 'react';
import { useEffect, useRef, useState } from 'react';
import {
  BackHandler,
  KeyboardAvoidingView,
  Platform,
  ScrollView,
  StyleSheet,
  TextInput,
  useWindowDimensions,
  View,
} from 'react-native';
import Animated, {
  Easing,
  FadeIn,
  FadeOut,
  interpolate,
  ReduceMotion,
  useAnimatedScrollHandler,
  useAnimatedStyle,
  useSharedValue,
  withTiming,
} from 'react-native-reanimated';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { useApi, useAsk, useAskByVoice, useChat, useChatThreads } from '@/api/hooks';
import type { ActiveFilter, AskResult, ChatTurn, ClarificationOption } from '@/api/types';
import { useSpokenAnswer } from '@/recording/useSpokenAnswer';
import { useSession } from '@/store/session';
import { newLevels, quiet, type Levels } from '@/talk/levels';
import { ErrorBanner, Screen } from '@/ui/components';
import { Composer, type AskMode } from '@/ui/Composer';
import {
  Arrive,
  AskAnswer,
  Failed,
  RecallAnswer,
  UserMessage,
  Working,
} from '@/ui/conversation';
import { Ambient } from '@/ui/glow';
import { Icon, type IconName } from '@/ui/Icon';
import { Logo } from '@/ui/Logo';
import { Appear, Tap } from '@/ui/motion';
import { PlasmaOrb } from '@/ui/PlasmaOrb';
import { floatingTabBar, sceneBelowTabBar } from '@/ui/tabBar';
import { Text } from '@/ui/Text';
import { alpha, colors, font, radius, space, type, themed } from '@/ui/theme';

type Message =
  | { id: string; kind: 'user'; text: string; heard?: boolean }
  | { id: string; kind: 'ask'; result: AskResult }
  | { id: string; kind: 'recall'; turn: ChatTurn }
  | { id: string; kind: 'failed'; text: string; question: string; mode: AskMode; userId: string };

/** A window dragged on the day ring; narrows the first Recall question. */
interface Frame {
  since: string;
  until: string;
  label?: string;
}

const ASK_PROMPTS = [
  'What did I promise this week?',
  'When am I free this week?',
  'What is still pending?',
  'What do I need to follow up on?',
  'Kal maine kya promise kiya tha?',
];
const RECALL_PROMPTS = [
  'What did we decide yesterday?',
  'What do I owe?',
  'Did I ever mention the exam?',
  'Kal kya karna hai?',
];
/** None of these names a time: the chip above the box is the time. */
const FRAMED_PROMPTS = ['What was going on?', 'Did I agree to anything?', 'Who was I talking to?'];
const PLAN = 'Help me plan my day';

const HINT: Record<AskMode, string> = {
  ask: 'A written answer from everything Audaxity knows. Each question stands alone.',
  recall: 'The exact words, found by person, day and place. Follow-ups keep what the last one found.',
};

function greeting(hour: number): string {
  if (hour < 5) return 'Up late';
  if (hour < 12) return 'Good morning';
  if (hour < 17) return 'Good afternoon';
  return 'Good evening';
}

/** expo-audio metering is dBFS (-160..0); speech sits around -45..-10. */
function levelFromDb(db: number | undefined): number {
  if (db === undefined || !Number.isFinite(db)) return 0;
  return Math.min(1, Math.max(0, (db + 50) / 40));
}

let next = 0;
const newId = () => `m${Date.now()}-${next++}`;

export default function AskScreen() {
  const [draft, setDraft] = useState('');
  const [mode, setMode] = useState<AskMode>('ask');
  const [open, setOpen] = useState(false);
  const [messages, setMessages] = useState<Message[]>([]);
  const [threadId, setThreadId] = useState<string | null>(null);
  const [title, setTitle] = useState<string | null>(null);
  const [frame, setFrame] = useState<Frame | null>(null);
  const [pending, setPending] = useState<AskMode | 'voice' | null>(null);
  const [listening, setListening] = useState(false);
  const [micError, setMicError] = useState<string | null>(null);
  const [focusedInput, setFocusedInput] = useState(false);
  const [showHistory, setShowHistory] = useState(false);
  const [showJump, setShowJump] = useState(false);
  const [composerHeight, setComposerHeight] = useState(132);

  const api = useApi();
  const ask = useAsk();
  const askByVoice = useAskByVoice();
  const chat = useChat();
  const threads = useChatThreads();
  const voice = useSpokenAnswer();
  const recorder = useAudioRecorder({ ...RecordingPresets.HIGH_QUALITY, isMeteringEnabled: true });
  const recorderState = useAudioRecorderState(recorder, 90);
  const level = useSharedValue(0);
  const levels = useRef<Levels>(newLevels());
  const router = useRouter();
  const navigation = useNavigation();
  const onScreen = useIsFocused();
  const insets = useSafeAreaInsets();
  const { width } = useWindowDimensions();
  const name = useSession((s) => s.account?.displayName ?? '').split(' ')[0];
  const input = useRef<React.ComponentRef<typeof TextInput>>(null);
  const feed = useRef<React.ComponentRef<typeof ScrollView>>(null);
  const nearBottom = useRef(true);
  const lastRecall = useRef('');
  const hour = new Date().getHours();
  const busy = pending !== null;

  // --- arriving from elsewhere (the day ring, Home, the old routes) ---------
  const params = useLocalSearchParams<{
    mode?: string;
    open?: string;
    since?: string;
    until?: string;
    label?: string;
    /** A question to put in the box, ready to send (e.g. from Places). */
    q?: string;
  }>();
  const arrival = [params.mode, params.open, params.since, params.until, params.q].join('|');
  const [seen, setSeen] = useState('||||');
  if (arrival !== seen) {
    setSeen(arrival);
    if (params.mode === 'ask' || params.mode === 'recall') setMode(params.mode);
    if (params.since && params.until) {
      // A new window is a new thread: an old thread's filter would fight it.
      setFrame({ since: params.since, until: params.until, label: params.label });
      setThreadId(null);
      setMessages([]);
      setTitle(null);
    }
    if (params.open) setOpen(true);
    if (params.q) setDraft(params.q);
  }

  // Consumed: cleared so the same link opens the conversation next time too.
  const arrived = !!(params.open || params.mode || params.since || params.q);
  useEffect(() => {
    if (arrived) {
      router.setParams({
        mode: undefined,
        open: undefined,
        since: undefined,
        until: undefined,
        label: undefined,
        q: undefined,
      });
    }
  }, [arrived, router]);

  // --- the move between landing and conversation ----------------------------
  const progress = useSharedValue(0);
  const pageHeight = useSharedValue(0);
  const boxHeight = useSharedValue(132);
  const slotY = useSharedValue(0);
  const scrollY = useSharedValue(0);
  const bottomGap = Math.max(insets.bottom, space.sm) + space.sm;

  useEffect(() => {
    progress.set(
      withTiming(open ? 1 : 0, {
        duration: 400,
        easing: Easing.bezier(0.22, 0.8, 0.24, 1),
        reduceMotion: ReduceMotion.System,
      }),
    );
    // Reading needs the room, and the tab bar would sit on the box.
    navigation.setOptions({
      tabBarStyle: open ? { display: 'none' as const } : floatingTabBar(insets.bottom),
      sceneStyle: open
        ? { backgroundColor: colors.bg, paddingBottom: 0 }
        : sceneBelowTabBar(insets.bottom),
    });
  }, [open, progress, navigation, insets.bottom]);

  useEffect(() => {
    if (!open) return;
    const sub = BackHandler.addEventListener('hardwareBackPress', () => {
      input.current?.blur();
      setShowHistory(false);
      setOpen(false);
      return true;
    });
    return () => sub.remove();
  }, [open]);

  const boxStyle = useAnimatedStyle(() => {
    const top = slotY.get() - scrollY.get();
    const bottom = pageHeight.get() - boxHeight.get() - bottomGap;
    return {
      opacity: pageHeight.get() > 0 ? 1 : 0,
      transform: [{ translateY: top + (bottom - top) * progress.get() }],
    };
  });
  const landingStyle = useAnimatedStyle(() => ({
    opacity: interpolate(progress.get(), [0, 0.5], [1, 0], 'clamp'),
    transform: [{ translateY: -28 * progress.get() }],
  }));
  const talkStyle = useAnimatedStyle(() => ({
    opacity: interpolate(progress.get(), [0.45, 1], [0, 1], 'clamp'),
  }));
  const onLandingScroll = useAnimatedScrollHandler((e) => {
    scrollY.set(e.contentOffset.y);
  });

  // The recorder reports loudness only, so it stands in for every band.
  useEffect(() => {
    const now = listening ? levelFromDb(recorderState.metering) : 0;
    level.set(withTiming(now, { duration: 90 }));
    if (listening) levels.current.mic = [now, now, now, now * 0.7];
    else quiet(levels.current);
  }, [listening, recorderState.metering, level]);

  // --- asking -----------------------------------------------------------------
  const add = (message: Message) => setMessages((prev) => [...prev, message]);

  async function send(
    text: string,
    as: AskMode = mode,
    options?: { drop?: string[]; replaces?: string[] },
  ) {
    const question = text.trim();
    if (!question || busy) return;
    voice.stop();
    setMicError(null);
    setOpen(true);
    setDraft('');
    nearBottom.current = true;
    const userId = newId();
    setMessages((prev) => [
      ...prev.filter((m) => !options?.replaces?.includes(m.id)),
      // Shown at once: waiting for the server before the question appears
      // makes the app feel like it did not hear you.
      { id: userId, kind: 'user', text: question },
    ]);
    setPending(as);
    try {
      if (as === 'ask') {
        add({ id: newId(), kind: 'ask', result: await ask.mutateAsync(question) });
      } else {
        lastRecall.current = question;
        const reply = await chat.mutateAsync({
          text: question,
          thread_id: threadId,
          drop: options?.drop,
          // First turn only. After that the thread carries the window
          // itself, and re-sending it would make its chip impossible to drop.
          ...(threadId === null && frame
            ? { since: frame.since, until: frame.until, time_label: frame.label }
            : null),
        });
        setThreadId(reply.thread_id);
        setTitle(reply.title || null);
        setFrame(null);
        add({ id: newId(), kind: 'recall', turn: reply.turn });
      }
    } catch (e) {
      add({
        id: newId(),
        kind: 'failed',
        text: e instanceof Error ? e.message : String(e),
        question,
        mode: as,
        userId,
      });
    } finally {
      setPending(null);
    }
  }

  async function toggleMic() {
    setMicError(null);
    if (!listening) {
      voice.stop();
      const permission = await AudioModule.requestRecordingPermissionsAsync();
      if (!permission.granted) {
        setMicError('Allow the microphone to ask by voice.');
        return;
      }
      try {
        await recorder.prepareToRecordAsync();
        recorder.record();
        setOpen(true);
        setListening(true);
      } catch {
        // Most often the always-on recording holds the microphone.
        setMicError('The microphone is busy. If your recording is on, type the question instead.');
      }
      return;
    }
    setListening(false);
    try {
      await recorder.stop();
    } catch {
      // Stopping a recorder that already stopped is fine.
    }
    const uri = recorder.uri;
    if (!uri) {
      setMicError('Nothing was recorded. Please try again.');
      return;
    }
    setPending('voice');
    nearBottom.current = true;
    try {
      const spoken = await askByVoice.mutateAsync(uri);
      add({ id: newId(), kind: 'user', text: spoken.transcript, heard: true });
      add({ id: newId(), kind: 'ask', result: spoken.result });
      // Asked aloud, answered aloud.
      void voice.speak(spoken.result.speech_parts ?? []);
    } catch (e) {
      setMicError(e instanceof Error ? e.message : String(e));
    } finally {
      setPending(null);
    }
  }

  /** Removing a chip re-runs the same question without that filter. */
  function dropFilter(filter: ActiveFilter) {
    if (lastRecall.current) void send(lastRecall.current, 'recall', { drop: [filter.dimension] });
  }

  /** "That day" becomes "on 21 November", in the user's own question. */
  function clarify(phrase: string, option: ClarificationOption) {
    const question = lastRecall.current;
    if (!question) return;
    const rewritten =
      phrase && question.includes(phrase)
        ? question.replace(phrase, option.label)
        : `${question} (${option.label})`;
    void send(rewritten, 'recall');
  }

  function startNew() {
    voice.stop();
    setMessages([]);
    setThreadId(null);
    setTitle(null);
    setFrame(null);
    setMicError(null);
    setShowHistory(false);
  }

  function leave() {
    input.current?.blur();
    setShowHistory(false);
    setOpen(false);
  }

  function goLive() {
    voice.stop();
    router.push('/talk');
  }

  async function openThread(id: string) {
    setShowHistory(false);
    if (!api) return;
    try {
      const thread = await api.chatThread(id);
      setMessages(
        thread.turns.map((turn) =>
          turn.role === 'user'
            ? { id: newId(), kind: 'user', text: turn.text }
            : { id: newId(), kind: 'recall', turn },
        ),
      );
      lastRecall.current = [...thread.turns].reverse().find((t) => t.role === 'user')?.text ?? '';
      setThreadId(thread.id);
      setTitle(thread.title || null);
      setFrame(null);
      setMode('recall');
      nearBottom.current = true;
    } catch (e) {
      setMicError(e instanceof Error ? e.message : String(e));
    }
  }

  // The filter in force is whatever the newest Recall answer reported.
  const lastTurn = [...messages].reverse().find((m) => m.kind === 'recall');
  const filters =
    mode === 'recall' && threadId && lastTurn?.kind === 'recall' ? lastTurn.turn.filters : [];
  const showScope = open && mode === 'recall' && (filters.length > 0 || !!frame);

  const prompts = frame
    ? FRAMED_PROMPTS
    : mode === 'recall'
      ? RECALL_PROMPTS
      : hour < 12
        ? [PLAN, ...ASK_PROMPTS.slice(0, 3)]
        : ASK_PROMPTS;

  const placeholder = listening
    ? ''
    : mode === 'recall'
      ? filters.length > 0
        ? 'Follow up, or ask something new…'
        : 'A person, a day, a place, a decision…'
      : messages.length > 0
        ? 'Ask another question…'
        : hour < 12
          ? 'Ask about today, or anything…'
          : 'Ask about anything you said…';

  const saved = threads.data ?? [];

  return (
    <Screen>
      <Ambient width={Math.min(width, 900)} level={focusedInput || listening || busy ? 1 : 0.25} />
      <KeyboardAvoidingView
        style={{ flex: 1 }}
        behavior={Platform.OS === 'ios' ? 'padding' : Platform.OS === 'android' ? 'height' : undefined}
      >
        <View
          style={{ flex: 1 }}
          onLayout={(e) => pageHeight.set(e.nativeEvent.layout.height)}
        >
          {/* The landing page: what the conversation looks like before it starts. */}
          <Animated.View
            pointerEvents={open ? 'none' : 'auto'}
            accessibilityElementsHidden={open}
            importantForAccessibility={open ? 'no-hide-descendants' : 'auto'}
            style={[StyleSheet.absoluteFill, landingStyle]}
          >
            <Animated.ScrollView
              onScroll={onLandingScroll}
              scrollEventThrottle={16}
              keyboardShouldPersistTaps="handled"
              contentContainerStyle={[styles.landing, { paddingTop: insets.top + space.lg }]}
            >
              {/* The orb is the way into a live voice conversation. */}
              <Appear style={{ alignItems: 'center' }}>
                <Tap
                 
                  accessibilityRole="button"
                  accessibilityLabel="Talk live: start a voice conversation"
                  onPress={goLive}
                  style={styles.orb}
                >
                  <PlasmaOrb size={148} mode="idle" compact paused={!onScreen || open} />
                </Tap>
                <Text style={styles.greeting}>
                  {greeting(hour)}
                  {name ? `, ${name}` : ''}
                </Text>
                <Text style={styles.hero}>What’s on your mind?</Text>
              </Appear>

              {/* Where the question box rests. The box itself floats above. */}
              <View
                style={{ height: composerHeight }}
                onLayout={(e) => slotY.set(e.nativeEvent.layout.y)}
              />

              <Appear index={2} style={[styles.column, { alignItems: 'center', gap: space.sm }]}>
                {messages.length > 0 ? (
                  <Tap
                    accessibilityRole="button"
                    accessibilityLabel="Continue your conversation"
                    onPress={() => setOpen(true)}
                    style={styles.resume}
                  >
                    <Icon name="forum" size={18} color={colors.accent} />
                    <Text style={[type.body, { flex: 1 }]} numberOfLines={1}>
                      Continue{title ? `: ${title}` : ' your conversation'}
                    </Text>
                    <Icon name="chevron_right" size={18} color={colors.textFaint} />
                  </Tap>
                ) : null}
                <Text style={[type.tiny, { textAlign: 'center' }]}>
                  Tap the orb to talk live. Answers come only from what you recorded.
                </Text>
              </Appear>
            </Animated.ScrollView>
          </Animated.View>

          {/* The conversation. */}
          <Animated.View
            pointerEvents={open ? 'auto' : 'none'}
            accessibilityElementsHidden={!open}
            importantForAccessibility={open ? 'auto' : 'no-hide-descendants'}
            style={[StyleSheet.absoluteFill, talkStyle]}
          >
            <View style={[styles.header, { paddingTop: insets.top + space.sm }]}>
              <View style={[styles.column, styles.headerRow]}>
                <HeaderButton icon="arrow_back" label="Back to Ask" onPress={leave} />
                <Text style={styles.title} numberOfLines={1}>
                  {title ?? (mode === 'recall' ? 'Recall' : 'Ask')}
                </Text>
                <HeaderButton
                  icon="history"
                  label="Saved Recall conversations"
                  onPress={() => setShowHistory(!showHistory)}
                  on={showHistory}
                />
                <HeaderButton icon="edit_square" label="New conversation" onPress={startNew} />
              </View>
            </View>

            <ScrollView
              ref={feed}
              keyboardShouldPersistTaps="handled"
              scrollEventThrottle={64}
              onScroll={(e) => {
                const { contentOffset, contentSize, layoutMeasurement } = e.nativeEvent;
                const near = contentSize.height - contentOffset.y - layoutMeasurement.height < 140;
                nearBottom.current = near;
                if (showJump === near) setShowJump(!near);
              }}
              // Follow new messages only for someone already at the bottom.
              onContentSizeChange={() => {
                if (nearBottom.current) feed.current?.scrollToEnd({ animated: true });
              }}
              contentContainerStyle={[
                styles.feed,
                { paddingBottom: composerHeight + bottomGap + space.xl },
              ]}
            >
              <View style={[styles.column, { gap: space.lg }]}>
                {micError ? <ErrorBanner message={micError} /> : null}

                {messages.length === 0 && !busy && !listening ? (
                  <View style={styles.empty}>
                    <Logo size={36} />
                    <Text style={styles.emptyTitle}>
                      {frame ? `Ask about ${frame.label ?? 'that stretch'}` : 'What would you like to remember?'}
                    </Text>
                    <Text style={[type.dim, { textAlign: 'center', maxWidth: 420 }]}>{HINT[mode]}</Text>
                    <View style={{ marginTop: space.md }}>
                      <Prompts items={prompts} from={0} centred onPick={(text) => void send(text)} />
                    </View>
                  </View>
                ) : null}

                {messages.map((m) => (
                  <Arrive key={m.id}>
                    {m.kind === 'user' ? (
                      <UserMessage text={m.text} heard={m.heard} />
                    ) : m.kind === 'ask' ? (
                      <AskAnswer
                        result={m.result}
                        speaking={voice.state}
                        onListen={() => void voice.speak(m.result.speech_parts ?? [])}
                        onStop={voice.stop}
                      />
                    ) : m.kind === 'recall' ? (
                      <RecallAnswer turn={m.turn} onClarify={clarify} />
                    ) : (
                      <Failed
                        message={m.text}
                        onRetry={() => void send(m.question, m.mode, { replaces: [m.id, m.userId] })}
                      />
                    )}
                  </Arrive>
                ))}

                {listening ? (
                  <Working label="Listening…" mode="listening" levels={levels} paused={!onScreen} />
                ) : pending ? (
                  <Working
                    paused={!onScreen}
                    label={
                      pending === 'voice'
                        ? 'Hearing your question…'
                        : pending === 'recall'
                          ? 'Searching what you recorded…'
                          : 'Searching your memories…'
                    }
                  />
                ) : null}
              </View>
            </ScrollView>

            {showJump && messages.length > 0 ? (
              <Animated.View
                entering={FadeIn.duration(160)}
                exiting={FadeOut.duration(120)}
                style={[styles.jump, { bottom: composerHeight + bottomGap + space.md }]}
              >
                <HeaderButton
                  icon="arrow_downward"
                  label="Jump to the latest message"
                  onPress={() => feed.current?.scrollToEnd({ animated: true })}
                />
              </Animated.View>
            ) : null}

            {showHistory ? (
              <Animated.View
                entering={FadeIn.duration(180)}
                exiting={FadeOut.duration(120)}
                style={[styles.historyWrap, { top: insets.top + 64 }]}
              >
                <View style={[styles.column, styles.history]}>
                  <Text style={type.label}>Saved Recall conversations</Text>
                  {threads.isLoading ? <Text style={type.dim}>Loading…</Text> : null}
                  {!threads.isLoading && saved.length === 0 ? (
                    <Text style={type.dim}>
                      None yet. Recall conversations are saved as you have them; Ask answers are not.
                    </Text>
                  ) : null}
                  <ScrollView style={{ maxHeight: 320 }}>
                    {saved.slice(0, 30).map((thread) => (
                      <Tap
                        key={thread.id}
                       
                        accessibilityRole="button"
                        accessibilityLabel={`Open ${thread.title || 'conversation'}`}
                        onPress={() => void openThread(thread.id)}
                        style={styles.historyRow}
                      >
                        <Text style={[type.body, { flex: 1 }]} numberOfLines={1}>
                          {thread.title || 'Untitled'}
                        </Text>
                        {thread.id === threadId ? <Text style={type.tiny}>open</Text> : null}
                      </Tap>
                    ))}
                  </ScrollView>
                </View>
              </Animated.View>
            ) : null}
          </Animated.View>

          {/* The question box: one instance, moved, never replaced. */}
          <Animated.View
            style={[styles.boxWrap, boxStyle]}
            onLayout={(e) => {
              const h = e.nativeEvent.layout.height;
              boxHeight.set(h);
              // The landing slot follows the box at rest, not the scope bar.
              if (!showScope && Math.abs(h - composerHeight) > 1) setComposerHeight(h);
              if (showScope && Math.abs(h - composerHeight) > 1) setComposerHeight(h);
            }}
          >
            {/* In a conversation the messages pass behind the box, not through it. */}
            <Animated.View pointerEvents="none" style={[styles.boxBack, talkStyle]} />
            <View style={styles.column}>
              {showScope ? (
                <Animated.View entering={FadeIn.duration(200)} style={styles.scope}>
                  <Text style={type.tiny}>Searching within (tap one to remove it)</Text>
                  <View style={styles.scopeRow}>
                    {frame ? (
                      <ScopeChip label={frame.label ?? 'the time you picked'} onPress={() => setFrame(null)} />
                    ) : null}
                    {filters.map((filter) => (
                      <ScopeChip
                        key={filter.dimension}
                        label={filter.label}
                        inherited={filter.origin === 'inherited'}
                        onPress={() => dropFilter(filter)}
                      />
                    ))}
                    {filters.length > 0 ? (
                      <Tap
                        accessibilityRole="button"
                        accessibilityLabel="Start over with no filters"
                        onPress={() => {
                          setThreadId(null);
                          setTitle(null);
                        }}
                        style={styles.scopeReset}
                      >
                        <Text style={type.dim}>Start over</Text>
                      </Tap>
                    ) : null}
                  </View>
                  {filters.some((f) => f.origin === 'inherited') ? (
                    <Text style={type.tiny}>Amber ones carried over from an earlier question.</Text>
                  ) : null}
                </Animated.View>
              ) : null}
              <Composer
                inputRef={input}
                value={draft}
                onChange={setDraft}
                onSubmit={() => void send(draft)}
                onMic={mode === 'ask' ? () => void toggleMic() : undefined}
                onLive={goLive}
                onFocus={(focused) => {
                  setFocusedInput(focused);
                  if (focused) setOpen(true);
                }}
                mode={mode}
                onMode={setMode}
                listening={listening}
                busy={busy}
                level={level}
                placeholder={placeholder}
              />
            </View>
          </Animated.View>
        </View>
      </KeyboardAvoidingView>
    </Screen>
  );
}

function Prompts({
  items,
  from,
  centred,
  onPick,
}: {
  items: string[];
  from: number;
  centred?: boolean;
  onPick: (text: string) => void;
}) {
  return (
    <View style={[styles.chips, centred && { justifyContent: 'center' }]}>
      {items.map((text, i) => (
        <Appear key={text} index={from + i}>
          <Tap accessibilityRole="button" accessibilityLabel={text} onPress={() => onPick(text)} style={styles.chip}>
            <Text style={styles.chipText}>{text}</Text>
          </Tap>
        </Appear>
      ))}
    </View>
  );
}

function HeaderButton({
  icon,
  label,
  onPress,
  on,
}: {
  icon: IconName;
  label: string;
  onPress: () => void;
  on?: boolean;
}) {
  return (
    <Tap
      accessibilityRole="button"
      accessibilityLabel={label}
      onPress={onPress}
      style={[styles.headerButton, on && { backgroundColor: colors.accentSoft }]}
    >
      <Icon name={icon} size={20} color={on ? colors.accent : colors.text} />
    </Tap>
  );
}

function ScopeChip({
  label,
  inherited,
  onPress,
}: {
  label: string;
  inherited?: boolean;
  onPress: () => void;
}) {
  const tone = inherited ? colors.warning : colors.accent;
  return (
    <Tap
      accessibilityRole="button"
      accessibilityLabel={`Stop searching within ${label}`}
      onPress={onPress}
      style={[styles.scopeChip, { borderColor: alpha(tone, 0.55), backgroundColor: alpha(tone, 0.12) }]}
    >
      <Text style={[styles.scopeText, { color: tone }]} numberOfLines={1}>
        {label}
      </Text>
      <Icon name="close" size={14} color={tone} />
    </Tap>
  );
}

const glass = () => ({
  backgroundColor: alpha(colors.surface, 0.72),
  borderWidth: 1,
  borderColor: alpha(colors.border, 0.9),
});

const styles = themed(() =>
  StyleSheet.create({
    /** A comfortable reading width, centred on a wide screen. */
    column: { width: '100%', maxWidth: 760, alignSelf: 'center' },

    landing: {
      flexGrow: 1,
      justifyContent: 'center',
      paddingHorizontal: space.lg,
      paddingBottom: space.xl,
      gap: space.lg,
    },
    orb: { width: 148, height: 148, marginBottom: space.md },
    greeting: { fontFamily: font.bodyMedium, fontSize: 15, color: colors.textDim, textAlign: 'center' },
    hero: {
      fontFamily: font.serif,
      fontSize: 36,
      lineHeight: 42,
      color: colors.text,
      textAlign: 'center',
      marginTop: space.xs,
    },
    resume: {
      ...glass(),
      flexDirection: 'row',
      alignItems: 'center',
      gap: space.sm,
      alignSelf: 'stretch',
      minHeight: 52,
      paddingHorizontal: space.md,
      borderRadius: radius.lg,
    },
    chips: { flexDirection: 'row', flexWrap: 'wrap', gap: space.sm },
    chip: {
      ...glass(),
      minHeight: 44,
      justifyContent: 'center',
      paddingHorizontal: space.md,
      borderRadius: radius.pill,
    },
    chipText: { fontFamily: font.bodyMedium, fontSize: 14, color: colors.text },

    header: { paddingHorizontal: space.md, paddingBottom: space.sm },
    headerRow: { flexDirection: 'row', alignItems: 'center', gap: space.xs },
    headerButton: {
      width: 44,
      height: 44,
      borderRadius: 22,
      alignItems: 'center',
      justifyContent: 'center',
    },
    title: {
      flex: 1,
      fontFamily: font.displayMedium,
      fontSize: 17,
      color: colors.text,
      marginLeft: space.xs,
    },
    feed: { paddingHorizontal: space.lg, paddingTop: space.md, flexGrow: 1 },
    empty: { alignItems: 'center', gap: space.sm, paddingTop: space.xxl },
    emptyTitle: {
      fontFamily: font.serif,
      fontSize: 28,
      lineHeight: 34,
      color: colors.text,
      textAlign: 'center',
      marginTop: space.sm,
    },
    jump: {
      position: 'absolute',
      alignSelf: 'center',
      borderRadius: 22,
      backgroundColor: colors.surface,
      borderWidth: 1,
      borderColor: colors.border,
      boxShadow: `0 4px 14px ${alpha('#000000', 0.16)}`,
    },
    historyWrap: { position: 'absolute', left: space.md, right: space.md },
    history: {
      gap: space.sm,
      padding: space.lg,
      borderRadius: radius.lg,
      backgroundColor: colors.surface,
      borderWidth: 1,
      borderColor: colors.border,
      boxShadow: `0 12px 32px ${alpha('#000000', 0.2)}`,
    },
    historyRow: {
      flexDirection: 'row',
      alignItems: 'center',
      gap: space.sm,
      minHeight: 48,
      borderTopWidth: 1,
      borderTopColor: alpha(colors.border, 0.7),
    },

    boxWrap: { position: 'absolute', top: 0, left: 0, right: 0, paddingHorizontal: space.lg },
    boxBack: {
      position: 'absolute',
      top: -space.md,
      left: 0,
      right: 0,
      bottom: -80,
      backgroundColor: alpha(colors.bg, 0.94),
    },
    scope: { gap: space.xs, paddingBottom: space.sm, paddingHorizontal: space.xs },
    scopeRow: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', gap: space.sm },
    scopeChip: {
      flexDirection: 'row',
      alignItems: 'center',
      gap: space.xs,
      minHeight: 36,
      maxWidth: 240,
      paddingHorizontal: space.md,
      borderRadius: radius.pill,
      borderWidth: 1,
    },
    scopeText: { fontFamily: font.bodySemi, fontSize: 13 },
    scopeReset: { minHeight: 36, justifyContent: 'center', paddingHorizontal: space.sm },
  }),
);
