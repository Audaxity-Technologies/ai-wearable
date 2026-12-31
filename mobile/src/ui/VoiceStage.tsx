/**
 * What teaching your voice looks like: the orb hears you, and a ring of
 * three parts closes as the three lines are read. When it closes, it knows
 * you. The words to read are the largest thing on the screen.
 *
 * What is kept is said here, before the first tap, not in a policy.
 */

import { StyleSheet, useWindowDimensions, View } from 'react-native';
import Animated, { FadeIn, ReduceMotion, useAnimatedProps, type SharedValue } from 'react-native-reanimated';
import Svg, { Circle } from 'react-native-svg';

import { LINES, type VoiceSetup } from '@/voice/useVoiceSetup';
import { Button } from './components';
import { Icon, type IconName } from './Icon';
import { PlasmaOrb } from './PlasmaOrb';
import { Text } from './Text';
import { colors, font, radius, space, themed, type } from './theme';

const AnimatedCircle = Animated.createAnimatedComponent(Circle);
const STROKE = 6;
/** The gap between two parts of the ring, in degrees. */
const GAP = 14;

function Part({
  index,
  size,
  filled,
  known,
}: {
  index: number;
  size: number;
  filled: SharedValue<number>;
  /** Taught before, perhaps on another day: closed, whatever was read now. */
  known: boolean;
}) {
  const r = (size - STROKE) / 2;
  const round = 2 * Math.PI * r;
  const arc = (round * (360 / LINES.length - GAP)) / 360;
  const turn = -90 + GAP / 2 + (index * 360) / LINES.length;
  const props = useAnimatedProps(() => {
    const share = known ? 1 : Math.min(1, Math.max(0, filled.get() - index));
    return { strokeDashoffset: arc * (1 - share), strokeOpacity: share > 0 ? 1 : 0 };
  });
  const shared = {
    cx: size / 2,
    cy: size / 2,
    r,
    fill: 'none',
    strokeWidth: STROKE,
    strokeLinecap: 'round' as const,
    transform: `rotate(${turn} ${size / 2} ${size / 2})`,
  };
  return (
    <>
      <Circle {...shared} stroke={colors.border} strokeDasharray={`${arc} ${round}`} />
      <AnimatedCircle {...shared} stroke={colors.mint} strokeDasharray={`${arc} ${round}`} animatedProps={props} />
    </>
  );
}

function Assurance({ icon, text }: { icon: IconName; text: string }) {
  return (
    <View style={styles.promise}>
      <Icon name={icon} size={18} color={colors.textDim} />
      <Text style={[type.dim, { flex: 1 }]}>{text}</Text>
    </View>
  );
}

export function VoiceStage({
  setup,
  title,
  shown = true,
}: {
  setup: VoiceSetup;
  title: string;
  /** False while its page is not the one on screen: nothing is drawn. */
  shown?: boolean;
}) {
  const { height } = useWindowDimensions();
  const { phase, line, hint, error, known } = setup;
  const size = height < 700 ? 164 : 216;
  const reading = phase === 'listening' || phase === 'got-it';
  const heading = known
    ? 'It knows your voice'
    : phase === 'saving'
      ? 'Learning your voice…'
      : title;

  return (
    <View style={styles.stage}>
      <View style={{ width: size, height: size, alignItems: 'center', justifyContent: 'center' }}>
        <PlasmaOrb
          size={size * 1.16}
          mode={phase === 'listening' ? 'listening' : phase === 'saving' ? 'thinking' : 'idle'}
          levels={setup.levels}
          paused={!shown}
        />
        <Svg width={size} height={size} style={StyleSheet.absoluteFill}>
          {LINES.map((text, i) => (
            <Part key={text} index={i} size={size} filled={setup.filled} known={known} />
          ))}
        </Svg>
        {known || phase === 'got-it' ? (
          <Animated.View
            entering={FadeIn.duration(160).reduceMotion(ReduceMotion.System)}
            style={[StyleSheet.absoluteFill, styles.center]}
          >
            <View style={styles.tick}>
              <Icon name="check" size={36} color={colors.onPastel} />
            </View>
          </Animated.View>
        ) : null}
      </View>

      {reading ? (
        <View style={styles.read}>
          <Text style={type.label}>
            {phase === 'got-it' ? 'Got it' : `Read aloud · ${line + 1} of ${LINES.length}`}
          </Text>
          <Text style={styles.line}>{LINES[line]}</Text>
          <Text
            accessibilityLiveRegion="polite"
            style={[type.dim, styles.middle, hint ? { color: colors.warning } : null]}
          >
            {hint ?? (phase === 'got-it' ? 'Next one coming…' : 'Or say anything you like, in any language.')}
          </Text>
        </View>
      ) : (
        <View style={styles.read}>
          <Text style={styles.title} accessibilityRole="header">
            {heading}
          </Text>
          <Text style={[type.body, styles.middle, { color: colors.textDim }]}>
            {known
              ? 'What you promise is filed as yours, and what others promise as theirs.'
              : phase === 'saving'
                ? 'A few seconds. You can carry on, it finishes by itself.'
                : 'When someone says “I’ll send it”, was it you or them? Read three short lines and it can tell.'}
          </Text>
          {error ? (
            <View style={styles.error} accessibilityLiveRegion="polite">
              <Icon name="error" size={18} color={colors.danger} />
              <Text style={[type.dim, { flex: 1, color: colors.text }]}>{error}</Text>
            </View>
          ) : !known && phase === 'ready' ? (
            <View style={styles.promises}>
              <Assurance icon="timer" text="About 30 seconds, somewhere quiet" />
              <Assurance icon="delete" text="The recordings are deleted once it has learned" />
              <Assurance icon="lock" text="Delete your voice any time in Settings" />
            </View>
          ) : known && setup.advice ? (
            <Text style={[type.dim, styles.middle]}>{setup.advice}</Text>
          ) : null}
        </View>
      )}
    </View>
  );
}

/** The buttons under it. `onDone` is where the person goes next. */
export function VoiceActions({
  setup,
  onDone,
  doneTitle,
  onSkip,
}: {
  setup: VoiceSetup;
  onDone: () => void;
  doneTitle: string;
  /** Leave without doing it. Always offered while it is not done. */
  onSkip: () => void;
}) {
  if (setup.known || setup.phase === 'saving' || setup.unavailable) {
    return <Button title={doneTitle} onPress={onDone} />;
  }
  if (setup.active) {
    return (
      <>
        <Button title="Stop" variant="secondary" onPress={setup.pause} />
        <Button title="Skip for now" variant="ghost" onPress={onSkip} style={styles.second} />
      </>
    );
  }
  return (
    <>
      <Button
        title={setup.unsent || setup.error ? 'Try again' : setup.begun ? 'Go on' : 'Start'}
        onPress={setup.start}
      />
      <Button title="Skip for now" variant="ghost" onPress={onSkip} style={styles.second} />
    </>
  );
}

const styles = themed(() => StyleSheet.create({
  stage: { alignSelf: 'stretch', alignItems: 'center', gap: space.xl },
  center: { alignItems: 'center', justifyContent: 'center' },
  tick: {
    width: 68,
    height: 68,
    borderRadius: 34,
    backgroundColor: colors.mint,
    alignItems: 'center',
    justifyContent: 'center',
  },
  read: { alignSelf: 'stretch', alignItems: 'center', gap: space.md, minHeight: 210 },
  title: {
    fontFamily: font.displayHeavy,
    fontSize: 32,
    lineHeight: 36,
    letterSpacing: -0.8,
    color: colors.text,
    textAlign: 'center',
  },
  line: {
    fontFamily: font.displayMedium,
    fontSize: 25,
    lineHeight: 33,
    letterSpacing: -0.3,
    color: colors.text,
    textAlign: 'center',
    maxWidth: 440,
  },
  middle: { textAlign: 'center', maxWidth: 420 },
  promises: { alignSelf: 'stretch', maxWidth: 440, gap: space.sm, marginTop: space.sm },
  promise: { flexDirection: 'row', alignItems: 'center', gap: space.md, paddingHorizontal: space.md },
  error: {
    alignSelf: 'stretch',
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.sm,
    backgroundColor: colors.dangerSoft,
    borderRadius: radius.md,
    padding: space.md,
  },
  second: { marginTop: space.xs },
}));
