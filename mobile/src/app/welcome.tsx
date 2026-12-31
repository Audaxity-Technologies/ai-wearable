/**
 * The first run: four pages. What it does, who is in charge, your voice
 * (done right here, or skipped), and the one permission worth explaining
 * before it is asked for.
 *
 * It does not teach the app. Nobody remembers five pages of text, so that is
 * left to the first steps on Home (ui/FirstSteps) and to Help.
 */

import { useRouter } from 'expo-router';
import { useState } from 'react';
import { StyleSheet, useWindowDimensions, View } from 'react-native';
import { Text } from '@/ui/Text';
import Animated, {
  interpolate,
  useAnimatedReaction,
  useAnimatedRef,
  useAnimatedScrollHandler,
  useAnimatedStyle,
  useSharedValue,
  type SharedValue,
} from 'react-native-reanimated';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { scheduleOnRN } from 'react-native-worklets';

import { requestPlacePermission } from '@/recording/place';
import { useSettings } from '@/store/settings';
import { Button } from '@/ui/components';
import { Icon, type IconName } from '@/ui/Icon';
import { Appear, Tap } from '@/ui/motion';
import { alpha, colors, font, radius, space, type, themed } from '@/ui/theme';
import { VoiceActions, VoiceStage } from '@/ui/VoiceStage';
import { useVoiceSetup } from '@/voice/useVoiceSetup';

interface Page {
  icon: IconName | null;
  tint: 'lilac' | 'coral' | 'sky' | 'mint';
  title: string;
  body: string;
  points: string[];
  /** Not read but done: see `VoiceStage`. */
  voice?: true;
}

const PAGES: Page[] = [
  {
    // Shown, not described: see `Example`.
    icon: null,
    tint: 'lilac',
    title: 'You talk.\nIt remembers.',
    body: 'Record a conversation, and Audaxity finds what was promised, by whom and by when.',
    points: [],
  },
  {
    icon: 'mic',
    tint: 'coral',
    title: 'You are in charge',
    body: 'It listens only when you start it, and does nothing until you say yes.',
    points: [
      'Tell people when you are recording',
      'Passwords and OTPs said aloud are hidden',
      'Delete any conversation, any time',
    ],
  },
  { icon: 'record_voice_over', tint: 'lilac', title: 'Teach it your voice', body: '', points: [], voice: true },
  {
    icon: 'location_on',
    tint: 'mint',
    title: 'Remember where',
    body: 'Keep roughly where each talk happened, so you can ask what was said at the office.',
    points: ['To about 100 metres, never your exact spot', 'Only while recording', 'Turn it off any time in Settings'],
  },
];

export default function Welcome() {
  const router = useRouter();
  const insets = useSafeAreaInsets();
  const { width } = useWindowDimensions();
  const setSettings = useSettings((s) => s.set);
  const welcomed = useSettings((s) => s.welcomed);
  const x = useSharedValue(0);
  const [page, setPage] = useState(0);
  const setup = useVoiceSetup();
  const scrollRef = useAnimatedRef<Animated.ScrollView>();

  const onScroll = useAnimatedScrollHandler((e) => {
    x.set(e.contentOffset.x);
  });

  async function finish() {
    setup.pause();
    await setSettings(welcomed ? { welcomed: true } : { welcomed: true, guide: true });
    // Home, wherever it was opened from: that is where the first steps are.
    router.dismissTo('/');
  }

  const last = page === PAGES.length - 1;
  const onVoice = PAGES[page]?.voice === true;

  // From the position itself: the web never says when a swipe has ended.
  useAnimatedReaction(
    () => Math.round(x.get() / width),
    (now, before) => {
      if (now !== before) scheduleOnRN(setPage, now);
    },
  );

  function next() {
    setup.pause();
    scrollRef.current?.scrollTo({ x: (page + 1) * width, animated: true });
  }

  async function allowPlace() {
    // The answer is honoured either way; it simply moves on.
    const result = await requestPlacePermission();
    await setSettings({ capturePlace: result.granted });
    await finish();
  }

  return (
    <View style={[styles.root, { paddingTop: insets.top, paddingBottom: insets.bottom + space.lg }]}>
      <View style={styles.top}>
        <Tap onPress={finish} accessibilityLabel="Skip" style={styles.skip}>
          <Text style={type.dim}>Skip</Text>
        </Tap>
      </View>

      <Animated.ScrollView
        ref={scrollRef}
        horizontal
        pagingEnabled
        // A swipe must not end a line half read.
        scrollEnabled={!setup.active}
        showsHorizontalScrollIndicator={false}
        style={{ flex: 1 }}
        contentContainerStyle={{ minHeight: '100%' }}
        onScroll={onScroll}
        scrollEventThrottle={16}
      >
        {PAGES.map((p, i) => (
          <View key={p.title} style={[styles.page, { width }]}>
            {p.voice ? (
              // Not drawn until it is near: the orb is the one costly thing here.
              page >= i - 1 ? <VoiceStage setup={setup} title={p.title} shown={page === i} /> : null
            ) : p.icon ? (
              <PageArt index={i} x={x} width={width} icon={p.icon} tint={colors[p.tint]} />
            ) : (
              <Example />
            )}
            {p.voice ? null : (
              <>
                <Text style={styles.title}>{p.title}</Text>
                <Text style={[type.body, styles.body]}>{p.body}</Text>
                <View style={styles.points}>
                  {p.points.map((pt) => (
                    <View key={pt} style={styles.point}>
                      <Icon name="check_circle" size={18} color={colors[p.tint]} />
                      <Text style={type.dim}>{pt}</Text>
                    </View>
                  ))}
                </View>
              </>
            )}
          </View>
        ))}
      </Animated.ScrollView>

      <View style={styles.dots}>
        {PAGES.map((p, i) => (
          <Dot key={p.title} index={i} x={x} width={width} />
        ))}
      </View>

      <Appear index={2} style={{ paddingHorizontal: space.xl }}>
        {onVoice ? (
          <VoiceActions setup={setup} onDone={next} doneTitle="Next" onSkip={next} />
        ) : (
          <Button
            title={last ? 'Allow location' : 'Next'}
            onPress={() => (last ? void allowPlace() : next())}
          />
        )}
        {last ? (
          <Button
            title="Not now"
            variant="ghost"
            onPress={() => void finish()}
            style={{ marginTop: space.xs }}
          />
        ) : null}
      </Appear>
    </View>
  );
}

/** One sentence, and what becomes of it. */
function Example() {
  return (
    <View
      style={styles.example}
      accessible
      accessibilityLabel="Example. You say: I will send Manan the budget by Friday. Audaxity suggests a reminder for Friday, and waits for your yes."
    >
      <View style={styles.said}>
        <Text style={styles.saidText}>“I’ll send Manan the budget by Friday.”</Text>
      </View>
      <Icon name="arrow_downward" size={22} color={colors.textFaint} />
      <View style={styles.found}>
        <View style={styles.foundIcon}>
          <Icon name="task_alt" size={20} color={colors.onPastel} />
        </View>
        <View style={{ flex: 1 }}>
          <Text style={styles.foundTitle}>Send Manan the budget</Text>
          <Text style={styles.foundDetail}>Friday · you promised</Text>
        </View>
      </View>
      <View style={styles.answers}>
        <View style={[styles.answer, { backgroundColor: colors.mint }]}>
          <Text style={styles.answerText}>Remind me</Text>
        </View>
        <View style={[styles.answer, { backgroundColor: colors.surfaceAlt }]}>
          <Text style={[styles.answerText, { color: colors.textDim }]}>No thanks</Text>
        </View>
      </View>
    </View>
  );
}

function PageArt({
  index,
  x,
  width,
  icon,
  tint,
}: {
  index: number;
  x: SharedValue<number>;
  width: number;
  icon: IconName;
  tint: string;
}) {
  // The art drifts and grows as its page swipes in: a small parallax that
  // makes the pages feel like places rather than slides.
  const style = useAnimatedStyle(() => {
    const p = x.get() / width - index;
    return {
      opacity: interpolate(p, [-1, 0, 1], [0, 1, 0], 'clamp'),
      transform: [
        { translateX: interpolate(p, [-1, 0, 1], [width * 0.25, 0, -width * 0.25], 'clamp') },
        { scale: interpolate(p, [-1, 0, 1], [0.7, 1, 0.7], 'clamp') },
      ],
    };
  });
  return (
    <Animated.View style={[styles.art, style]}>
      <View style={[styles.artCircle, { backgroundColor: tint, borderColor: alpha(tint, 0.5) }]}>
        <Icon name={icon} size={72} color={colors.onPastel} />
      </View>
    </Animated.View>
  );
}

function Dot({ index, x, width }: { index: number; x: SharedValue<number>; width: number }) {
  const style = useAnimatedStyle(() => {
    const p = Math.abs(x.get() / width - index);
    return {
      width: interpolate(p, [0, 1], [24, 8], 'clamp'),
      opacity: interpolate(p, [0, 1], [1, 0.35], 'clamp'),
    };
  });
  return <Animated.View style={[styles.dot, style]} />;
}

const styles = themed(() => StyleSheet.create({
  root: { flex: 1, backgroundColor: colors.bg },
  top: { flexDirection: 'row', justifyContent: 'flex-end', paddingHorizontal: space.lg },
  skip: { padding: space.md },
  // The web wraps each page in a box of its own, which does not stretch it.
  page: { minHeight: '100%', paddingHorizontal: space.xl, justifyContent: 'center', alignItems: 'center' },
  art: { height: 200, justifyContent: 'center', alignItems: 'center', marginBottom: space.xl },
  example: { alignSelf: 'stretch', maxWidth: 420, gap: space.sm, alignItems: 'center', marginBottom: space.xl },
  said: {
    alignSelf: 'flex-end',
    backgroundColor: colors.lilac,
    borderRadius: radius.lg,
    borderBottomRightRadius: 4,
    padding: space.lg,
  },
  saidText: { fontSize: 17, lineHeight: 23, color: colors.onPastel },
  found: {
    alignSelf: 'stretch',
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.md,
    backgroundColor: colors.surface,
    borderRadius: radius.lg,
    padding: space.lg,
  },
  foundIcon: {
    width: 38,
    height: 38,
    borderRadius: 12,
    backgroundColor: colors.butter,
    alignItems: 'center',
    justifyContent: 'center',
  },
  foundTitle: { fontSize: 16, fontWeight: '600', color: colors.text },
  foundDetail: { fontSize: 13, color: colors.textDim, marginTop: 2 },
  answers: { alignSelf: 'stretch', flexDirection: 'row', gap: space.sm },
  answer: { flex: 1, borderRadius: radius.pill, paddingVertical: space.md, alignItems: 'center' },
  answerText: { fontSize: 14, fontWeight: '600', color: colors.onPastel },
  artCircle: {
    width: 150,
    height: 150,
    borderRadius: 75,
    borderWidth: 1,
    alignItems: 'center',
    justifyContent: 'center',
  },
  title: { fontFamily: font.displayHeavy, fontSize: 32, lineHeight: 36, letterSpacing: -0.8, color: colors.text, textAlign: 'center' },
  body: { textAlign: 'center', color: colors.textDim, marginTop: space.md },
  points: { marginTop: space.xl, gap: space.sm, alignSelf: 'stretch' },
  point: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.sm,
    backgroundColor: colors.surface,
    borderRadius: radius.md,
    paddingVertical: space.sm,
    paddingHorizontal: space.md,
  },
  dots: { flexDirection: 'row', justifyContent: 'center', gap: 6, marginVertical: space.lg },
  dot: { height: 8, borderRadius: 4, backgroundColor: colors.accent },
}));
