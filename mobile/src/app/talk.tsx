/**
 * Talk: a spoken conversation with your own memory.
 *
 * A room of its own, not another page: the orb in the middle, one line of
 * status, the last thing said, and three controls within thumb reach.
 *
 * The orb is the interface. It is driven by the real audio (see
 * `PlasmaOrb`), and each state of the talk moves differently:
 *
 *   idle        breathing, faint currents
 *   connecting  currents gather toward the core
 *   listening   follows your microphone; ripples come in from the skin
 *   thinking    a slow, tight swirl (it is searching your conversations)
 *   speaking    follows Audaxity's voice; waves leave the core
 *   muted       settled and dim; the talk stays open
 *   off         ended or failed: low, with the reason and a way back
 *
 * Cutting in is not a state: the voice level falls, yours rises, and the
 * same picture carries on.
 *
 * In a browser there is no live voice (it needs the Android app), so the
 * mic button opens a preview instead: the orb reacts to your microphone and
 * nothing is sent anywhere.
 */

import { useIsFocused, useLocalSearchParams, useRouter } from 'expo-router';
import type React from 'react';
import { useEffect, useRef, useState } from 'react';
import { Platform, ScrollView, StyleSheet, useWindowDimensions, View } from 'react-native';
import Animated, {
  FadeIn,
  FadeOut,
  ReduceMotion,
  useAnimatedStyle,
  useSharedValue,
  withTiming,
} from 'react-native-reanimated';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { dayLabel } from '@/actions/carryOut';
import { useCarried } from '@/actions/waiting';
import { useMicPreview } from '@/talk/micPreview';
import type { Offer } from '@/talk/conversation';
import { DecidedLine, OfferCard, WhoCard } from '@/talk/OfferCard';
import { useTalk } from '@/talk/useTalk';
import { Screen } from '@/ui/components';
import { Ambient } from '@/ui/glow';
import { Icon, type IconName } from '@/ui/Icon';
import { Tap } from '@/ui/motion';
import { PlasmaOrb, type OrbMode } from '@/ui/PlasmaOrb';
import { Text } from '@/ui/Text';
import { alpha, colors, font, formatDate, radius, space, type, themed } from '@/ui/theme';

const STATUS: Record<OrbMode, string> = {
  idle: 'Tap to start',
  connecting: 'Connecting…',
  listening: 'Listening…',
  thinking: 'Thinking…',
  speaking: 'Speaking…',
  muted: 'Muted',
  off: 'Talk ended',
};

function RoundButton({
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
      accessibilityState={{ selected: !!on }}
      onPress={onPress}
      style={[styles.round, on && { backgroundColor: colors.accentSoft, borderColor: colors.accent }]}
    >
      <Icon name={icon} size={22} color={on ? colors.accent : colors.text} />
    </Tap>
  );
}

/** For looking at the card in a browser; see `demo` below. */
const DEMO_OFFER = (state: string): Offer | null =>
  state === 'ask' || state === 'tap'
    ? {
        offer: 'demo',
        state,
        decision: 'approve',
        items: [{ title: 'Call the dentist', when: 'tomorrow, Friday 25 December at 2 in the afternoon' }],
      }
    : null;

export default function TalkScreen() {
  const { talk, speaking, error, paused, available, start, stop, answer, vouch, levels, muted, setMuted } =
    useTalk();
  const preview = useMicPreview(levels);
  const router = useRouter();
  const focused = useIsFocused();
  const insets = useSafeAreaInsets();
  const { width, height } = useWindowDimensions();
  const [showAll, setShowAll] = useState(false);
  const scroll = useRef<React.ComponentRef<typeof ScrollView>>(null);

  const talking = !['idle', 'ended'].includes(talk.phase);
  const live = talking || preview.on;
  const problem = error ?? preview.error ?? (talk.phase === 'ended' ? talk.note : null);
  const words = talk.lines.reduce((n, line) => n + line.text.length, 0);

  // Development only, in a browser: /talk?demo=speaking holds the orb in one
  // state with a made-up voice, so every state can be checked without a
  // phone. It never runs in a built app.
  const params = useLocalSearchParams<{ demo?: string; card?: string; about?: string }>();
  const demo =
    __DEV__ && Platform.OS === 'web' && params.demo && params.demo in STATUS
      ? (params.demo as OrbMode)
      : null;
  useEffect(() => {
    if (demo !== 'listening' && demo !== 'speaking') return;
    let t = 0;
    const id = setInterval(() => {
      t += 0.08;
      const env = Math.min(1, Math.max(0, 0.35 + 0.45 * Math.sin(t * 2.1) + 0.25 * Math.sin(t * 7.3)));
      levels.current[demo === 'speaking' ? 'voice' : 'mic'] = [env, env * 0.8, env, env * 0.6];
    }, 80);
    return () => clearInterval(id);
  }, [demo, levels]);

  const offer = demo && params.card ? DEMO_OFFER(params.card) : talk.offer;
  const who = demo ? params.card === 'who' : talk.who;

  // Opened from Approvals to go through them: that tap was the start.
  const about = params.about === 'approvals' ? 'approvals' : undefined;
  const began = useRef(false);
  useEffect(() => {
    if (!about || began.current || !available) return;
    began.current = true;
    void start(about);
  }, [about, available, start]);

  // What was set on the phone once the talk was over.
  const carried = useCarried((s) => s.done);

  const mode: OrbMode = demo
    ? demo
    : preview.on
    ? 'listening'
    : talk.phase === 'connecting'
      ? 'connecting'
      : talk.phase === 'looking'
        ? 'thinking'
        : talking && speaking
          ? 'speaking'
          : talking && muted
            ? 'muted'
            : talking
              ? 'listening'
              : problem
                ? 'off'
                : 'idle';

  // The orb keeps its drawn size; opening the transcript shrinks it in place.
  const orb = Math.round(Math.min(width, 440, height * 0.52));
  const small = useSharedValue(0);
  useEffect(() => {
    small.set(withTiming(showAll ? 1 : 0, { duration: 220, reduceMotion: ReduceMotion.System }));
  }, [showAll, small]);
  const orbBox = useAnimatedStyle(() => ({ height: orb * (1 - 0.56 * small.get()) }));
  const orbScale = useAnimatedStyle(() => ({ transform: [{ scale: 1 - 0.5 * small.get() }] }));

  useEffect(() => {
    if (showAll) scroll.current?.scrollToEnd({ animated: true });
  }, [words, showAll]);

  const begin = () => {
    if (available) void start(about);
    else void preview.start();
  };
  const end = () => {
    if (preview.on) preview.stop();
    else stop();
  };

  const last = talk.lines[talk.lines.length - 1];
  const before = talk.lines[talk.lines.length - 2];
  const status = preview.on
    ? 'Listening… (preview)'
    : !live && problem
      ? talk.phase === 'ended'
        ? 'Talk ended'
        : 'Could not start'
      : STATUS[mode];

  return (
    <Screen>
      <Ambient width={width} level={live ? 1 : 0.3} />

      <View style={[styles.top, { paddingTop: insets.top + space.sm }]}>
        <RoundButton icon="keyboard_arrow_down" label="Close" onPress={() => router.back()} />
        <View style={styles.pill}>
          <View style={[styles.dot, { backgroundColor: live ? colors.success : colors.textFaint }]} />
          <Text style={styles.pillText}>{live ? 'Live' : 'Audaxity Live'}</Text>
        </View>
        <RoundButton
          icon="subject"
          label={showAll ? 'Hide the transcript' : 'Show the transcript'}
          onPress={() => setShowAll(!showAll)}
          on={showAll}
        />
      </View>

      <View style={styles.stage}>
        <Animated.View style={[styles.orbBox, orbBox]}>
          <Animated.View
            entering={FadeIn.duration(300).reduceMotion(ReduceMotion.System)}
          >
            <Animated.View style={orbScale}>
              <Tap
               
                accessibilityRole="button"
                accessibilityLabel={live ? 'Audaxity is live' : 'Start talking'}
                disabled={live}
                onPress={begin}
              >
                <PlasmaOrb size={orb} mode={mode} levels={levels} paused={!focused} />
              </Tap>
            </Animated.View>
          </Animated.View>
        </Animated.View>

        <Animated.View key={status} entering={FadeIn.duration(220)}>
          <Text
            accessibilityLiveRegion="polite"
            style={[styles.status, live && mode !== 'muted' && { color: colors.accent }]}
          >
            {status}
          </Text>
        </Animated.View>

        {showAll ? (
          <Animated.View entering={FadeIn.duration(200)} style={{ flex: 1, alignSelf: 'stretch' }}>
            <ScrollView ref={scroll} contentContainerStyle={styles.transcript}>
              {talk.lines.length === 0 ? (
                <Text style={[type.dim, { textAlign: 'center' }]}>Nothing said yet.</Text>
              ) : null}
              {talk.lines.map((line) => (
                <View key={line.id} style={[styles.bubble, line.who === 'you' ? styles.you : styles.it]}>
                  <Text style={type.body}>{line.text.trim()}</Text>
                </View>
              ))}
            </ScrollView>
          </Animated.View>
        ) : (
          <View style={styles.captions}>
            {problem && !live ? (
              <Animated.View entering={FadeIn.duration(260)} style={{ alignItems: 'center', gap: space.md }}>
                <Text style={[type.body, { textAlign: 'center', color: colors.textDim }]}>{problem}</Text>
                <Tap accessibilityRole="button" accessibilityLabel="Start again" onPress={begin} style={styles.retry}>
                  <Icon name="refresh" size={18} color={colors.text} />
                  <Text style={styles.retryText}>Start again</Text>
                </Tap>
              </Animated.View>
            ) : null}
            {preview.on ? (
              <Text style={[type.dim, { textAlign: 'center' }]}>
                The orb is following your microphone. Nothing is recorded or sent. Conversations
                need the Android app.
              </Text>
            ) : null}
            {before && !problem ? (
              <Text numberOfLines={2} style={[styles.caption, styles.captionOld]}>
                {before.text.trim()}
              </Text>
            ) : null}
            {last && !(problem && !live) ? (
              <Animated.View key={last.id} entering={FadeIn.duration(200)}>
                <Text numberOfLines={5} style={[styles.caption, last.who === 'you' && { color: colors.textDim }]}>
                  {last.text.trim()}
                </Text>
              </Animated.View>
            ) : null}
            {!last && !problem && !live ? (
              <Text style={[type.dim, { textAlign: 'center' }]}>
                Ask about anything you said or heard, in Hindi or English.
              </Text>
            ) : null}
          </View>
        )}
      </View>

      {who ? <WhoCard onConfirm={() => void vouch()} /> : null}
      {offer && !who ? <OfferCard offer={offer} onAnswer={(yes) => answer(offer.offer, yes)} /> : null}
      {talk.decided && !offer && !who ? <DecidedLine decided={talk.decided} /> : null}
      {!live && talk.decided && carried.length > 0
        ? carried.map((c) => (
            <Text key={c.id} accessibilityLiveRegion="polite" style={[type.dim, styles.carried]}>
              {c.title}: {c.lines.join(' ')}
            </Text>
          ))
        : null}

      {!offer && !who && (talk.sources.length > 0 || talk.proposed || talk.day) ? (
        <ScrollView
          horizontal
          showsHorizontalScrollIndicator={false}
          contentContainerStyle={styles.chips}
          style={{ flexGrow: 0 }}
        >
          {talk.proposed ? (
            <Tap
              accessibilityRole="button"
              accessibilityLabel="Waiting for your approval"
              onPress={() => router.push('/approvals')}
              style={[styles.chip, { backgroundColor: colors.butter, borderColor: colors.butter }]}
            >
              <Icon name="pending_actions" size={16} color={colors.onPastel} />
              <Text style={[type.dim, { color: colors.onPastel }]}>Waiting for your approval</Text>
            </Tap>
          ) : null}
          {talk.day ? (
            <Tap
              accessibilityRole="button"
              accessibilityLabel={`Open the plan for ${dayLabel(talk.day)}`}
              onPress={() => router.push(`/tasks?view=plan&date=${talk.day}`)}
              style={styles.chip}
            >
              <Icon name="calendar_today" size={16} color={colors.textDim} />
              <Text style={type.dim}>{dayLabel(talk.day)}</Text>
            </Tap>
          ) : null}
          {talk.sources.slice(0, 6).map((source) => (
            <Tap
              key={`${source.kind}-${source.id}`}
              disabled={!source.session_id}
              accessibilityLabel={`Open ${source.title}`}
              onPress={() => source.session_id && router.push(`/conversation/${source.session_id}`)}
              style={styles.chip}
            >
              <Icon name="history" size={16} color={colors.textDim} />
              <Text style={type.dim} numberOfLines={1}>
                {source.title}
              </Text>
              <Text style={type.tiny}>{formatDate(source.occurred_at)}</Text>
            </Tap>
          ))}
        </ScrollView>
      ) : null}

      <View style={[styles.dock, { paddingBottom: insets.bottom + space.lg }]}>
        <View style={styles.controls}>
          <View style={styles.side}>
            {talking ? (
              <Animated.View entering={FadeIn.duration(160)} exiting={FadeOut.duration(150)}>
                <RoundButton
                  icon={muted ? 'mic_off' : 'mic'}
                  label={muted ? 'Unmute the microphone' : 'Mute the microphone'}
                  onPress={() => setMuted(!muted)}
                  on={muted}
                />
              </Animated.View>
            ) : null}
          </View>

          {live ? (
            <Animated.View key="end" entering={FadeIn.duration(160)}>
              <Tap accessibilityRole="button" accessibilityLabel="End the talk" onPress={end} style={styles.end}>
                <Icon name="call_end" size={24} color={colors.onPastel} />
                <Text style={styles.endText}>End</Text>
              </Tap>
            </Animated.View>
          ) : (
            <Animated.View key="start" entering={FadeIn.duration(160)}>
              <Tap accessibilityRole="button" accessibilityLabel="Start talking" onPress={begin} style={styles.main}>
                <Icon name="mic" size={30} color={colors.onInk} />
              </Tap>
            </Animated.View>
          )}

          <View style={styles.side}>
            <RoundButton
              icon="keyboard"
              label="Type instead"
              onPress={() => {
                end();
                router.back();
              }}
            />
          </View>
        </View>
        <Text style={[type.tiny, styles.privacy]}>
          {paused
            ? 'Your recording is paused while you talk.'
            : live
              ? ' '
              : 'Your voice goes to Google to be answered. The talk is not saved.'}
        </Text>
      </View>
    </Screen>
  );
}

const styles = themed(() =>
  StyleSheet.create({
    top: {
      flexDirection: 'row',
      alignItems: 'center',
      justifyContent: 'space-between',
      paddingHorizontal: space.lg,
      paddingBottom: space.sm,
    },
    pill: {
      flexDirection: 'row',
      alignItems: 'center',
      gap: space.sm,
      paddingHorizontal: space.md,
      height: 34,
      borderRadius: radius.pill,
      backgroundColor: alpha(colors.surface, 0.7),
      borderWidth: 1,
      borderColor: alpha(colors.border, 0.9),
    },
    pillText: { fontFamily: font.bodySemi, fontSize: 13, color: colors.text, letterSpacing: 0.2 },
    dot: { width: 7, height: 7, borderRadius: 4 },
    round: {
      width: 48,
      height: 48,
      borderRadius: 24,
      alignItems: 'center',
      justifyContent: 'center',
      backgroundColor: alpha(colors.surface, 0.7),
      borderWidth: 1,
      borderColor: alpha(colors.border, 0.9),
    },
    stage: { flex: 1, alignItems: 'center', justifyContent: 'center' },
    orbBox: { alignItems: 'center', justifyContent: 'center', overflow: 'visible' },
    status: {
      fontFamily: font.bodySemi,
      fontSize: 12,
      letterSpacing: 1.6,
      textTransform: 'uppercase',
      color: colors.textDim,
      textAlign: 'center',
    },
    captions: {
      minHeight: 132,
      alignSelf: 'stretch',
      paddingHorizontal: space.xl,
      marginTop: space.md,
      gap: space.sm,
    },
    caption: {
      fontFamily: font.displayMedium,
      fontSize: 20,
      lineHeight: 27,
      letterSpacing: -0.2,
      color: colors.text,
      textAlign: 'center',
    },
    carried: { textAlign: 'center', marginHorizontal: space.xl, marginBottom: space.sm },
    captionOld: { color: colors.textFaint, fontSize: 15, lineHeight: 21 },
    retry: {
      flexDirection: 'row',
      alignItems: 'center',
      gap: space.sm,
      height: 44,
      paddingHorizontal: space.lg,
      borderRadius: radius.pill,
      backgroundColor: alpha(colors.surface, 0.8),
      borderWidth: 1,
      borderColor: colors.border,
    },
    retryText: { fontFamily: font.bodySemi, fontSize: 14, color: colors.text },
    transcript: { padding: space.lg, gap: space.sm, paddingBottom: space.xl },
    bubble: {
      maxWidth: '86%',
      borderRadius: radius.lg,
      paddingHorizontal: space.md,
      paddingVertical: space.sm,
    },
    you: { alignSelf: 'flex-end', backgroundColor: colors.accentSoft, borderBottomRightRadius: radius.sm },
    it: {
      alignSelf: 'flex-start',
      backgroundColor: alpha(colors.surface, 0.85),
      borderWidth: 1,
      borderColor: colors.border,
      borderBottomLeftRadius: radius.sm,
    },
    chips: { gap: space.sm, paddingHorizontal: space.lg, paddingBottom: space.sm },
    chip: {
      flexDirection: 'row',
      alignItems: 'center',
      gap: space.xs,
      maxWidth: 260,
      height: 38,
      paddingHorizontal: space.md,
      borderRadius: radius.pill,
      backgroundColor: alpha(colors.surface, 0.7),
      borderWidth: 1,
      borderColor: alpha(colors.border, 0.9),
    },
    dock: { alignItems: 'center', paddingTop: space.sm },
    controls: {
      flexDirection: 'row',
      alignItems: 'center',
      justifyContent: 'center',
      gap: space.xl,
      height: 76,
    },
    side: { width: 48, height: 48 },
    main: {
      width: 72,
      height: 72,
      borderRadius: 36,
      alignItems: 'center',
      justifyContent: 'center',
      backgroundColor: colors.ink,
      shadowColor: colors.accent,
      shadowOpacity: 0.45,
      shadowRadius: 22,
      shadowOffset: { width: 0, height: 4 },
      elevation: 10,
    },
    end: {
      flexDirection: 'row',
      alignItems: 'center',
      gap: space.sm,
      height: 60,
      paddingHorizontal: space.xl,
      borderRadius: 30,
      backgroundColor: colors.coral,
    },
    endText: { fontFamily: font.bodySemi, fontSize: 16, color: colors.onPastel },
    privacy: { textAlign: 'center', marginTop: space.md, paddingHorizontal: space.xl, minHeight: 15 },
  }),
);
