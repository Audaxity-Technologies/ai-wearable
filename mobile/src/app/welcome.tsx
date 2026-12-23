/**
 * The first-run tour: four pages, each one thing the app does.
 *
 * Shown once. It is the answer to "I didn't know it could do that":
 * someone who skips it still finds everything as tiles on Home, but someone
 * who swipes through knows in 20 seconds what took a week to discover by
 * tapping around. Settings can show it again.
 */

import { useRouter } from 'expo-router';
import { useState } from 'react';
import { StyleSheet, useWindowDimensions, View } from 'react-native';
import { Text } from '@/ui/Text';
import Animated, {
  interpolate,
  useAnimatedRef,
  useAnimatedScrollHandler,
  useAnimatedStyle,
  useSharedValue,
  type SharedValue,
} from 'react-native-reanimated';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { requestPlacePermission } from '@/recording/place';
import { useSettings } from '@/store/settings';
import { Button } from '@/ui/components';
import { Icon, type IconName } from '@/ui/Icon';
import { Logo } from '@/ui/Logo';
import { Appear, Tap } from '@/ui/motion';
import { alpha, colors, font, radius, space, type, themed } from '@/ui/theme';

const PAGES: { icon: IconName | null; tint: 'lilac' | 'coral' | 'sky' | 'mint'; title: string; body: string; points: string[] }[] = [
  {
    icon: null,
    tint: 'lilac',
    title: 'Your conversations,\nremembered',
    body: 'Audaxity listens when you ask it to, and remembers what was said, promised and decided.',
    points: ['Encrypted with your own key', 'Passwords and OTPs said aloud are hidden', 'Delete any conversation, any time'],
  },
  {
    icon: 'mic',
    tint: 'coral',
    title: 'Tap once to record',
    body: 'The big button on Home. It keeps going with the screen locked, and a notification lets you stop it.',
    points: ['Quiet stretches are skipped', 'Works offline and uploads later', 'Tell people when it is on'],
  },
  {
    icon: 'location_on',
    tint: 'mint',
    title: 'Remember where',
    body: 'Each recording keeps roughly where it happened, so later you can ask what was said at the office, or find every talk at one place.',
    points: ['About a building’s width, never your exact spot', 'Only while recording', 'Turn it off any time in Settings'],
  },
  {
    icon: 'auto_awesome',
    tint: 'sky',
    title: 'Ask, by voice or text',
    body: '"What did I promise Riya?" "What happened last time I priced low?" Every answer shows the exact words it came from.',
    points: ['Speak and hear the answer', 'Advice from your own past', 'Says so when it does not know'],
  },
  {
    icon: 'task_alt',
    tint: 'mint',
    title: 'It does the follow-up',
    body: 'Tasks, reminders and promises are pulled out for you. Nothing happens until you approve it.',
    points: ['Approvals tab shows what is waiting', 'Open loops: what you owe, and are owed', 'Everything else is a tile on Home'],
  },
];

export default function Welcome() {
  const router = useRouter();
  const insets = useSafeAreaInsets();
  const { width } = useWindowDimensions();
  const setSettings = useSettings((s) => s.set);
  const x = useSharedValue(0);
  const [page, setPage] = useState(0);
  const scrollRef = useAnimatedRef<Animated.ScrollView>();

  const onScroll = useAnimatedScrollHandler((e) => {
    x.set(e.contentOffset.x);
  });

  async function finish() {
    await setSettings({ welcomed: true });
    if (router.canGoBack()) router.back();
    else router.replace('/');
  }

  const last = page === PAGES.length - 1;
  const asksPlace = PAGES[page]?.icon === 'location_on';

  function next() {
    scrollRef.current?.scrollTo({ x: (page + 1) * width, animated: true });
  }

  async function allowPlace() {
    // The answer is honoured either way; the tour simply moves on.
    const result = await requestPlacePermission();
    await setSettings({ capturePlace: result.granted });
    next();
  }

  return (
    <View style={[styles.root, { paddingTop: insets.top, paddingBottom: insets.bottom + space.lg }]}>
      <View style={styles.top}>
        <Tap onPress={finish} accessibilityLabel="Skip the tour" style={styles.skip}>
          <Text style={type.dim}>Skip</Text>
        </Tap>
      </View>

      <Animated.ScrollView
        ref={scrollRef}
        horizontal
        pagingEnabled
        showsHorizontalScrollIndicator={false}
        onScroll={onScroll}
        scrollEventThrottle={16}
        onMomentumScrollEnd={(e) => setPage(Math.round(e.nativeEvent.contentOffset.x / width))}
      >
        {PAGES.map((p, i) => (
          <View key={p.title} style={[styles.page, { width }]}>
            <PageArt index={i} x={x} width={width} icon={p.icon} tint={colors[p.tint]} />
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
          </View>
        ))}
      </Animated.ScrollView>

      <View style={styles.dots}>
        {PAGES.map((p, i) => (
          <Dot key={p.title} index={i} x={x} width={width} />
        ))}
      </View>

      <Appear index={2} style={{ paddingHorizontal: space.xl }}>
        <Button
          title={last ? 'Record your first talk' : asksPlace ? 'Allow location' : 'Next'}
          onPress={() => {
            if (last) void finish();
            else if (asksPlace) void allowPlace();
            else next();
          }}
        />
        {asksPlace ? (
          <Button title="Not now" variant="ghost" onPress={next} style={{ marginTop: space.xs }} />
        ) : null}
      </Appear>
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
  icon: IconName | null;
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
      {icon ? (
        <View style={[styles.artCircle, { backgroundColor: tint, borderColor: alpha(tint, 0.5) }]}>
          <Icon name={icon} size={72} color={colors.onPastel} />
        </View>
      ) : (
        <Logo size={150} />
      )}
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
  page: { paddingHorizontal: space.xl, justifyContent: 'center', alignItems: 'center' },
  art: { height: 200, justifyContent: 'center', alignItems: 'center', marginBottom: space.xl },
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
