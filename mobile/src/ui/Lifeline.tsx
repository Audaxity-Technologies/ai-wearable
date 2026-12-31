/**
 * The Lifeline: a day drawn as a trunk of time with a branch per
 * conversation.
 *
 * Time runs down the screen. Each conversation leaves the trunk as a
 * curve that draws itself in, ending at a card in that conversation's
 * colour; the things that mattered in it (promises, decisions, asks) sit on
 * the card as chips, and a chip opens to the exact words. A stretch with
 * nothing recorded is drawn as a dashed trunk with its length written on
 * it, never hidden, so a sparse day reads as unrecorded, not as empty.
 * Today ends in a glowing tip at "now".
 *
 * Rows are laid out in order rather than to scale: on a day with two
 * conversations an hour-accurate line would be a long empty pole.
 */

import { useEffect, useState } from 'react';
import { StyleSheet, View } from 'react-native';
import Animated, {
  ReduceMotion,
  useAnimatedProps,
  useSharedValue,
  withDelay,
  withTiming,
} from 'react-native-reanimated';
import Svg, { Circle, Line, Path } from 'react-native-svg';

import type { LifelineBranch, LifelineDay } from '@/api/types';

import { Icon, type IconName } from './Icon';
import { Appear, Beacon, Tap } from './motion';
import { Text } from './Text';
import { alpha, colors, font, formatTime, radius, space, themed } from './theme';

const AnimatedPath = Animated.createAnimatedComponent(Path);

/** Where the trunk runs inside its column. */
const TRUNK_X = 10;
const COL_W = 46;

const ACT: Record<string, { icon: IconName; label: string }> = {
  commitment: { icon: 'handshake', label: 'Promise' },
  decision: { icon: 'gavel', label: 'Decided' },
  assignment: { icon: 'flag', label: 'Asked' },
  requirement: { icon: 'bolt', label: 'Needed' },
};

/** A stable pastel per person, so Manan is the same colour every day. */
export function branchTint(branch: LifelineBranch, index: number): string {
  const tints = [colors.lilac, colors.mint, colors.pink, colors.sky, colors.butter, colors.peach];
  const key = branch.people[0] ?? branch.place ?? '';
  if (!key) return tints[index % tints.length];
  let hash = 0;
  for (const ch of key) hash = (hash * 31 + ch.charCodeAt(0)) >>> 0;
  return tints[hash % tints.length];
}

export function talkTime(seconds: number): string {
  const minutes = Math.round(seconds / 60);
  if (minutes < 1) return seconds > 0 ? '<1m' : '0m';
  if (minutes < 60) return `${minutes}m`;
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  return m ? `${h}h ${m}m` : `${h}h`;
}

function span(startIso: string, endIso: string): string {
  const ms = new Date(endIso).getTime() - new Date(startIso).getTime();
  return talkTime(Math.max(0, ms / 1000));
}

/** The curve from the trunk out to a card, drawing itself in. */
function BranchCurve({ tint, index }: { tint: string; index: number }) {
  const length = 64;
  const progress = useSharedValue(length);
  useEffect(() => {
    progress.set(
      withDelay(
        120 + Math.min(index, 8) * 90,
        withTiming(0, { duration: 650, reduceMotion: ReduceMotion.System }),
      ),
    );
  }, [index, progress]);
  const animatedProps = useAnimatedProps(() => ({ strokeDashoffset: progress.get() }));
  return (
    <Svg width={COL_W} height={44} style={StyleSheet.absoluteFill}>
      <AnimatedPath
        d={`M ${TRUNK_X} 12 C ${TRUNK_X} 34, ${TRUNK_X + 12} 36, ${COL_W} 36`}
        stroke={tint}
        strokeWidth={3}
        strokeLinecap="round"
        fill="none"
        strokeDasharray={length}
        animatedProps={animatedProps}
      />
      <Circle cx={TRUNK_X} cy={12} r={6} fill={tint} stroke={colors.bg} strokeWidth={3} />
    </Svg>
  );
}

function Trunk({ dashed = false }: { dashed?: boolean }) {
  if (!dashed) return <View style={styles.trunk} />;
  return (
    <Svg width={COL_W} height="100%" style={StyleSheet.absoluteFill}>
      <Line
        x1={TRUNK_X}
        x2={TRUNK_X}
        y1={0}
        y2="100%"
        stroke={colors.textFaint}
        strokeWidth={2}
        strokeDasharray="3 7"
        strokeLinecap="round"
      />
    </Svg>
  );
}

function BranchRow({
  branch,
  index,
  onOpen,
}: {
  branch: LifelineBranch;
  index: number;
  onOpen: (sessionId: string) => void;
}) {
  const tint = branchTint(branch, index);
  const [openQuote, setOpenQuote] = useState<number | null>(null);
  const who = branch.people.length ? `with ${branch.people.slice(0, 3).join(', ')}` : null;

  return (
    <Appear index={index} style={styles.row}>
      <View style={styles.timeCol}>
        <Text style={styles.time}>{formatTime(branch.start)}</Text>
      </View>
      <View style={styles.trunkCol}>
        <Trunk />
        <BranchCurve tint={tint} index={index} />
      </View>
      {/* The card is not itself a button: the chips inside it are, and a
          button inside a button is one tap target fighting another. */}
      <View style={[styles.card, { backgroundColor: tint }]}>
        <Tap
          accessibilityLabel={`Open ${branch.title ?? 'conversation'}`}
          onPress={() => onOpen(branch.session_id)}
         
          style={{ gap: 6 }}
        >
        <View style={styles.cardTop}>
          {branch.live ? (
            <View style={styles.live}>
              <Beacon color={colors.record} size={7} />
              <Text style={styles.liveText}>LIVE</Text>
            </View>
          ) : null}
          <Text style={styles.meta}>
            {formatTime(branch.start)} – {branch.live ? 'now' : formatTime(branch.end)} ·{' '}
            {span(branch.start, branch.end)}
          </Text>
        </View>
        <Text style={styles.title} numberOfLines={2}>
          {branch.title ?? (branch.live ? 'Listening…' : 'A conversation')}
        </Text>
        {who || branch.place ? (
          <View style={styles.whoRow}>
            {who ? (
              <>
                <Icon name="person" size={14} color={alpha(colors.onPastel, 0.7)} />
                <Text style={styles.who} numberOfLines={1}>
                  {who}
                </Text>
              </>
            ) : null}
            {branch.place ? (
              <>
                <Icon name="place" size={14} color={alpha(colors.onPastel, 0.7)} />
                <Text style={styles.who} numberOfLines={1}>
                  {branch.place}
                </Text>
              </>
            ) : null}
          </View>
        ) : null}
        </Tap>
        {branch.items.length ? (
          <View style={styles.chips}>
            {branch.items.slice(0, 4).map((item, i) => {
              const act = ACT[item.act] ?? ACT.requirement;
              const open = openQuote === i;
              return (
                <Tap
                  key={`${item.title}-${i}`}
                  accessibilityLabel={`${act.label}: ${item.title}`}
                  onPress={() => setOpenQuote(open ? null : i)}
                  style={[styles.chip, open && styles.chipOpen]}
                >
                  <View style={styles.chipHead}>
                    <Icon name={act.icon} size={14} color={colors.onPastel} />
                    <Text style={styles.chipText} numberOfLines={open ? undefined : 1}>
                      {item.title}
                    </Text>
                  </View>
                  {open ? <Text style={styles.chipQuote}>&ldquo;{item.quote}&rdquo;</Text> : null}
                </Tap>
              );
            })}
          </View>
        ) : null}
      </View>
    </Appear>
  );
}

function GapRow({ start, end, index }: { start: string; end: string; index: number }) {
  return (
    <Appear index={index} style={[styles.row, { minHeight: 46 }]}>
      <View style={styles.timeCol} />
      <View style={styles.trunkCol}>
        <Trunk dashed />
      </View>
      <View style={styles.gap}>
        <Text style={styles.gapText}>
          not recorded · {formatTime(start)}–{formatTime(end)} · {span(start, end)}
        </Text>
      </View>
    </Appear>
  );
}

function NowTip({ now, recording }: { now: string; recording: boolean }) {
  return (
    <View style={[styles.row, { alignItems: 'center', minHeight: 56 }]}>
      <View style={styles.timeCol}>
        <Text style={[styles.time, { color: colors.text }]}>{formatTime(now)}</Text>
      </View>
      <View style={[styles.trunkCol, { alignSelf: 'stretch' }]}>
        <View style={styles.trunkStub} />
        <View style={styles.tip}>
          <Beacon color={colors.coral} size={16} />
        </View>
      </View>
      <Text style={styles.nowText}>{recording ? 'now · still listening' : 'now'}</Text>
    </View>
  );
}

/** One day, top to bottom. */
export function LifelineView({
  day,
  onOpen,
}: {
  day: LifelineDay;
  onOpen: (sessionId: string) => void;
}) {
  type Entry =
    | { kind: 'branch'; at: string; branch: LifelineBranch }
    | { kind: 'gap'; at: string; start: string; end: string };
  const entries: Entry[] = [
    ...day.branches.map((branch) => ({ kind: 'branch' as const, at: branch.start, branch })),
    ...day.gaps.map((gap) => ({ kind: 'gap' as const, at: gap.start, ...gap })),
  ].sort((a, b) => a.at.localeCompare(b.at) || (a.kind === 'gap' ? 1 : -1));

  const recording = day.branches.some((b) => b.live);
  return (
    <View>
      {entries.map((entry, i) =>
        entry.kind === 'branch' ? (
          <BranchRow key={entry.branch.session_id} branch={entry.branch} index={i} onOpen={onOpen} />
        ) : (
          <GapRow key={`gap-${entry.start}`} start={entry.start} end={entry.end} index={i} />
        ),
      )}
      {day.is_today && day.now ? <NowTip now={day.now} recording={recording} /> : null}
    </View>
  );
}

const styles = themed(() =>
  StyleSheet.create({
    row: { flexDirection: 'row', alignItems: 'stretch' },
    timeCol: { width: 50, paddingTop: 4 },
    time: { fontFamily: font.bodyMedium, fontSize: 11.5, color: colors.textFaint },
    trunkCol: { width: COL_W },
    trunk: {
      position: 'absolute',
      left: TRUNK_X - 1.25,
      top: 0,
      bottom: 0,
      width: 2.5,
      borderRadius: 2,
      backgroundColor: colors.line,
    },
    trunkStub: {
      position: 'absolute',
      left: TRUNK_X - 1.25,
      top: 0,
      height: '50%',
      width: 2.5,
      backgroundColor: colors.line,
    },
    tip: { position: 'absolute', left: TRUNK_X - 8, top: '50%', marginTop: -8 },
    nowText: { fontFamily: font.serifItalic, fontSize: 18, color: colors.textDim },
    card: {
      flex: 1,
      marginTop: 18,
      marginBottom: space.md,
      borderRadius: radius.xl,
      padding: space.lg,
      gap: 6,
    },
    cardTop: { flexDirection: 'row', alignItems: 'center', gap: space.sm },
    meta: { fontFamily: font.bodyMedium, fontSize: 12, color: alpha(colors.onPastel, 0.65) },
    live: {
      flexDirection: 'row',
      alignItems: 'center',
      gap: 6,
      backgroundColor: colors.onPastel,
      borderRadius: radius.pill,
      paddingHorizontal: 8,
      paddingVertical: 3,
    },
    liveText: { fontFamily: font.bodyBold, fontSize: 10, color: '#FFFFFF', letterSpacing: 1 },
    title: {
      fontFamily: font.display,
      fontSize: 20,
      lineHeight: 24,
      color: colors.onPastel,
      letterSpacing: -0.3,
    },
    whoRow: { flexDirection: 'row', alignItems: 'center', gap: 4, flexWrap: 'wrap' },
    who: { fontSize: 13, color: alpha(colors.onPastel, 0.75), marginRight: space.sm },
    chips: { gap: 6, marginTop: 4 },
    chip: {
      backgroundColor: 'rgba(255,255,255,0.55)',
      borderRadius: radius.md,
      paddingHorizontal: 10,
      paddingVertical: 7,
    },
    chipOpen: { backgroundColor: 'rgba(255,255,255,0.8)' },
    chipHead: { flexDirection: 'row', alignItems: 'center', gap: 6 },
    chipText: { flex: 1, fontSize: 13, fontWeight: '600', color: colors.onPastel },
    chipQuote: {
      fontFamily: font.serifItalic,
      fontSize: 16,
      lineHeight: 20,
      color: alpha(colors.onPastel, 0.8),
      marginTop: 4,
    },
    gap: { flex: 1, justifyContent: 'center', paddingVertical: space.md },
    gapText: { fontFamily: font.serifItalic, fontSize: 16, color: colors.textFaint },
  }),
);
