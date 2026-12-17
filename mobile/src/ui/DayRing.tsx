/**
 * The day, as a ring.
 *
 * ## What this is, and what it deliberately is not
 *
 * It is NOT a clock you rotate to a time. That interface implies a
 * continuous day behind it, and this app does not have one: recording
 * happens in segments, quiet audio is discarded on the phone, and the OS
 * sometimes freezes the app outright. Dialling to 15:40 on a day with no
 * recording at 15:40 either shows nothing - which reads as broken - or
 * shows the nearest thing, which is the app inventing coverage.
 *
 * It is a map of where the data IS. Each tick is ten minutes. A tick with
 * nothing behind it stays visibly empty, so the first thing the ring tells
 * you is which parts of your day were captured at all - the question the
 * user actually hit in use, having asked "what did I do yesterday" and
 * received nothing, with no way to tell an empty day from a failed one.
 *
 * ## Why ticks rather than smooth arcs
 *
 * Partly honesty: a tick is ten minutes wide and cannot pretend to a
 * precision the underlying segments do not have. Partly that it needs no
 * native dependency - `react-native-svg` would mean another native rebuild,
 * and this is 144 plain Views.
 *
 * ## What encodes what
 *
 * - **position**   - time of day, midnight at the top, clockwise
 * - **presence**   - whether anything at all was recorded then
 * - **colour**     - which place, by `place_key`, never by name
 * - **length**     - how much of those ten minutes was recorded
 * - **brightness** - how much of THAT was speech
 *
 * Length is coverage, and that is not a cosmetic choice. Most real
 * conversations here are ten to forty seconds long, so a tick drawn at full
 * height for any recording at all would show a thirteen-second exchange as
 * ten solid minutes - overstating coverage by up to forty-five times, on
 * the one screen whose entire purpose is to be honest about coverage. A
 * short recording gets a short stub: present, and visibly slight.
 *
 * Brightness is the arc's average density spread evenly across its ticks.
 * That one IS a texture rather than a per-minute claim - the ring knows
 * exactly when audio exists, and only roughly how dense each minute of it
 * was - which is why it rides on the softer channel.
 */

import {
  memo,
  useEffect,
  useMemo,
  useRef,
  type ReactNode,
} from 'react';
import {
  PanResponder,
  StyleSheet,
  View,
  type GestureResponderEvent,
} from 'react-native';
import { Text } from './Text';

import type { DayArc, DayRing } from '@/api/types';
import { colors, placePalette, placeUnknown, type, themed } from '@/ui/theme';

/** Ten minutes each. Fine enough to see a coffee break, coarse enough that
 *  144 Views stay cheap and no tick over-claims its precision. */
export const TICKS = 144;
export const MINUTES_PER_TICK = 1440 / TICKS;

const TICK_WIDTH = 3;
/** A recorded tick is drawn a little wider than an empty one as well as
 *  longer, so "something happened here" survives being only forty seconds
 *  long - which most real conversations are. */
const TICK_WIDTH_ON = 4;
const TICK_EMPTY = 3;
const TICK_MIN = 11;
const TICK_MAX = 28;

/** Where the tick band starts, measured in from the edge. */
const BAND_INSET = 40;
/** How far inside the band a touch stops meaning "a time" and starts
 *  meaning "clear". Measured from the band, not from the centre, so the
 *  readout in the middle stays tappable at any screen width. */
const DEAD_ZONE_GAP = 30;

/** A drag shorter than this is a tap on one moment, not a range. */
const TAP_MINUTES = 16;

export interface RingSelection {
  startMin: number;
  endMin: number;
}

interface Bucket {
  /** Minutes of this tick covered by a recording, 0..MINUTES_PER_TICK. */
  covered: number;
  /** Minutes of that coverage estimated to be speech. */
  talk: number;
  colour: string;
}

export function minuteLabel(minute: number): string {
  const total = Math.max(0, Math.min(1440, Math.round(minute)));
  const hour = Math.floor(total / 60) % 24;
  const min = total % 60;
  return `${String(hour).padStart(2, '0')}:${String(min).padStart(2, '0')}`;
}

/**
 * Colour per place, ordered by how long the day was spent there.
 *
 * Keyed on `place_key` rather than the name because every un-geocoded fix
 * is called "an unnamed place" - colouring by name would paint a day that
 * moved three times in one colour and imply it never moved at all.
 */
export function placeColours(ring: DayRing): Map<string, string> {
  const out = new Map<string, string>();
  ring.places.forEach((place, index) => {
    out.set(place.key, placePalette[index % placePalette.length]);
  });
  return out;
}

export function colourForArc(
  arc: DayArc,
  palette: Map<string, string>,
): string {
  return palette.get(arc.place_key) ?? placeUnknown;
}

/** The arc covering a minute, or the nearest one within `slack`. */
export function arcAtMinute(
  ring: DayRing,
  minute: number,
  slack = MINUTES_PER_TICK * 2,
): DayArc | null {
  const inside = ring.arcs.find(
    (arc) => minute >= arc.start_min && minute <= arc.end_min,
  );
  if (inside) return inside;

  let best: DayArc | null = null;
  let bestGap = Infinity;
  for (const arc of ring.arcs) {
    const gap =
      minute < arc.start_min ? arc.start_min - minute : minute - arc.end_min;
    if (gap < bestGap) {
      bestGap = gap;
      best = arc;
    }
  }
  return bestGap <= slack ? best : null;
}

function buildBuckets(ring: DayRing, palette: Map<string, string>): Bucket[] {
  const buckets: Bucket[] = Array.from({ length: TICKS }, () => ({
    covered: 0,
    talk: 0,
    colour: placeUnknown,
  }));

  for (const arc of ring.arcs) {
    const colour = colourForArc(arc, palette);
    const first = Math.max(0, Math.floor(arc.start_min / MINUTES_PER_TICK));
    const last = Math.min(
      TICKS - 1,
      Math.floor(Math.max(0, arc.end_min - 0.001) / MINUTES_PER_TICK),
    );
    for (let index = first; index <= last; index += 1) {
      const from = index * MINUTES_PER_TICK;
      const overlap =
        Math.min(arc.end_min, from + MINUTES_PER_TICK) -
        Math.max(arc.start_min, from);
      if (overlap <= 0) continue;
      const bucket = buckets[index];
      // Longest contributor wins the colour, so a tick straddling a move
      // takes the place most of it was spent at rather than whichever arc
      // happened to be drawn last.
      if (overlap > bucket.covered) bucket.colour = colour;
      bucket.covered = Math.min(MINUTES_PER_TICK, bucket.covered + overlap);
      bucket.talk += overlap * arc.density;
    }
  }
  return buckets;
}

const Tick = memo(function Tick({
  index,
  size,
  bucket,
  selected,
  dimmed,
}: {
  index: number;
  size: number;
  bucket: Bucket;
  selected: boolean;
  /** Something else is selected, so this one steps back. */
  dimmed: boolean;
}) {
  const centre = size / 2;
  const base = centre - BAND_INSET;
  const recorded = bucket.covered > 0;
  // Length is coverage: a forty-second conversation is a stub, ten recorded
  // minutes is a full tick. Square-rooted so that a short recording is still
  // clearly visible rather than vanishing into the empty ticks - the scale
  // is generous at the bottom, but it never reaches full height for
  // something that was not actually ten minutes long.
  const share = Math.min(1, bucket.covered / MINUTES_PER_TICK);
  const length = recorded
    ? TICK_MIN + (TICK_MAX - TICK_MIN) * Math.sqrt(share)
    : TICK_EMPTY;
  // Brightness is how much of that coverage was speech.
  const density = bucket.covered > 0 ? bucket.talk / bucket.covered : 0;

  // Selection is drawn as a spotlight - the chosen ticks widen and the rest
  // step back - rather than with a glow. `shadow*` does nothing on Android
  // without `elevation`, so a shadow-based highlight would be invisible on
  // the only device this runs on.
  // Only a tick with something behind it reacts to being selected. Growing
  // the empty ones turned a selected gap into a row of blobs, which read as
  // data where there is none - the one thing this screen must never do.
  const lit = selected && recorded;
  const width = lit ? TICK_WIDTH_ON + 2 : recorded ? TICK_WIDTH_ON : TICK_WIDTH;
  const grown = lit ? length + 3 : length;

  const angle = index * (360 / TICKS);
  const radians = ((angle - 90) * Math.PI) / 180;
  const distance = base + grown / 2;
  const x = centre + Math.cos(radians) * distance;
  const y = centre + Math.sin(radians) * distance;

  // An hour mark on an empty stretch, so the dial still reads as a clock
  // when there is nothing on it.
  const isHour = index % 6 === 0;

  return (
    <View
      pointerEvents="none"
      style={{
        position: 'absolute',
        left: x - width / 2,
        top: y - grown / 2,
        width,
        height: grown,
        borderRadius: width / 2,
        transform: [{ rotate: `${angle}deg` }],
        backgroundColor: recorded
          ? bucket.colour
          : isHour
            ? colors.border
            : colors.surfaceAlt,
        opacity: dimmed
          ? 0.26
          : recorded
            ? 0.45 + 0.55 * Math.min(1, density)
            : 1,
      }}
    />
  );
});

function Marker({
  size,
  minute,
  colour,
  outset,
  diameter = 6,
}: {
  size: number;
  minute: number;
  colour: string;
  outset: number;
  diameter?: number;
}) {
  const centre = size / 2;
  const radians = ((minute / 1440) * 360 - 90) * (Math.PI / 180);
  const distance = centre - BAND_INSET + outset;
  return (
    <View
      pointerEvents="none"
      style={{
        position: 'absolute',
        left: centre + Math.cos(radians) * distance - diameter / 2,
        top: centre + Math.sin(radians) * distance - diameter / 2,
        width: diameter,
        height: diameter,
        borderRadius: diameter / 2,
        backgroundColor: colour,
      }}
    />
  );
}

export interface DayRingDialProps {
  ring: DayRing;
  size: number;
  selection: RingSelection | null;
  /** A tap on one moment of the dial. */
  onPickMinute: (minute: number) => void;
  /** A drag across the dial: an explicit window, in local minutes. */
  onPickRange: (startMin: number, endMin: number) => void;
  /** A tap in the middle. */
  onClear: () => void;
  /** Whatever belongs in the hole: the screen owns the words. */
  children?: ReactNode;
}

export function DayRingDial({
  ring,
  size,
  selection,
  onPickMinute,
  onPickRange,
  onClear,
  children,
}: DayRingDialProps) {
  const palette = useMemo(() => placeColours(ring), [ring]);
  const buckets = useMemo(() => buildBuckets(ring, palette), [ring, palette]);

  // Live drag state. Kept in refs so moving a thumb across the dial does not
  // re-render 144 ticks per frame; the committed range arrives on release,
  // and the in-progress one is reported only when it crosses a tick.
  const dragStart = useRef<number | null>(null);
  const lastReported = useRef<number>(-1);
  /** Whether this touch began on the band. Decides who wins the gesture:
   *  a drag on the band is a selection, a drag from the middle is the page
   *  being scrolled. */
  const onBand = useRef(false);

  /**
   * The current props, for the gesture closures to read.
   *
   * The responder is built ONCE - see below - so it cannot close over
   * `size` or the callbacks directly without going stale. Updated in an
   * effect rather than during render, which is also what stops the
   * linter flagging a ref read in the render path.
   */
  const latest = useRef({ size, onPickMinute, onPickRange, onClear });
  useEffect(() => {
    latest.current = { size, onPickMinute, onPickRange, onClear };
  });

  const toMinute = (event: GestureResponderEvent): number | null => {
    const { locationX, locationY } = event.nativeEvent;
    const centre = latest.current.size / 2;
    const dx = locationX - centre;
    const dy = locationY - centre;
    // The dead zone is measured from the band rather than being a fixed
    // radius, so the numbers in the middle stay tappable-to-clear at every
    // screen width.
    if (Math.hypot(dx, dy) < centre - BAND_INSET - DEAD_ZONE_GAP) return null;
    // atan2(dx, -dy): zero pointing up, increasing clockwise, which is how
    // a dial is read.
    let degrees = (Math.atan2(dx, -dy) * 180) / Math.PI;
    if (degrees < 0) degrees += 360;
    return (degrees / 360) * 1440;
  };

  /**
   * Built once, for the life of the component.
   *
   * It used to be rebuilt whenever `size` or a callback changed, which
   * replaces the handler object mid-gesture and can drop a drag the user
   * is in the middle of. Everything it needs that can change is read
   * through `latest` instead.
   */
  const responder = useMemo(
    () =>
      // Every ref read below happens inside a gesture callback, which
      // runs on touch and never during render. The rule flags the object
      // literal because it cannot see that they are deferred.
      // eslint-disable-next-line react-hooks/refs
      PanResponder.create({
        onStartShouldSetPanResponder: () => true,
        // Deliberately never claims a gesture it did not start.
        //
        // The obvious version - claim any move that is currently over the
        // band - hijacks the page. A swipe that begins below the ring and
        // travels up CROSSES the band on its way, the dial grabs it
        // mid-flight, and scrolling the screen silently selects an hour of
        // the user's day. Observed exactly that: one swipe to scroll, and
        // 15:11-16:02 was selected.
        onMoveShouldSetPanResponder: () => false,
        // A gesture that began in the middle is handed to the ScrollView
        // the moment it turns into a scroll; one that began on the band is
        // kept, so a deliberate drag is never stolen back.
        onPanResponderTerminationRequest: () => !onBand.current,
        onPanResponderGrant: (event) => {
          const minute = toMinute(event);
          dragStart.current = minute;
          onBand.current = minute !== null;
          lastReported.current = -1;
          if (minute === null) latest.current.onClear();
        },
        onPanResponderMove: (event) => {
          const from = dragStart.current;
          if (from === null) return;
          const minute = toMinute(event);
          if (minute === null) return;
          // One update per tick crossed, not per frame.
          const tick = Math.floor(minute / MINUTES_PER_TICK);
          if (tick === lastReported.current) return;
          lastReported.current = tick;
          if (Math.abs(minute - from) >= TAP_MINUTES) {
            latest.current.onPickRange(
              Math.min(from, minute),
              Math.max(from, minute),
            );
          }
        },
        onPanResponderRelease: (event) => {
          const from = dragStart.current;
          dragStart.current = null;
          onBand.current = false;
          if (from === null) return;
          const minute = toMinute(event) ?? from;
          // A range that wraps midnight is not supported on purpose: this
          // screen is one day, and the short way round is ambiguous.
          if (Math.abs(minute - from) < TAP_MINUTES) {
            latest.current.onPickMinute(from);
          } else {
            latest.current.onPickRange(
              Math.min(from, minute),
              Math.max(from, minute),
            );
          }
        },
        onPanResponderTerminate: () => {
          dragStart.current = null;
          onBand.current = false;
        },
      }),
    // Built once: replacing the handler object mid-gesture can drop a
    // drag the user is in the middle of. Everything that changes is read
    // through `latest`.
    [],
  );

  const inSelection = (index: number): boolean => {
    if (!selection) return false;
    const middle = index * MINUTES_PER_TICK + MINUTES_PER_TICK / 2;
    return middle >= selection.startMin && middle <= selection.endMin;
  };

  // Dimming only earns its keep when there is something to spotlight.
  // Selecting an empty stretch would otherwise grey out the whole day to
  // draw attention to nothing.
  const spotlit = useMemo(
    () =>
      selection !== null &&
      buckets.some(
        (bucket, index) => bucket.covered > 0 && inSelection(index),
      ),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [buckets, selection],
  );

  return (
    <View style={{ width: size, height: size, alignSelf: 'center' }}>
      {/* The day itself: a faint full circle, so an empty day still looks
          like a day rather than a blank area of screen. */}
      <View
        pointerEvents="none"
        style={{
          position: 'absolute',
          left: BAND_INSET - 6,
          top: BAND_INSET - 6,
          width: size - (BAND_INSET - 6) * 2,
          height: size - (BAND_INSET - 6) * 2,
          borderRadius: size,
          borderWidth: 1,
          borderColor: colors.surfaceAlt,
        }}
      />

      {buckets.map((bucket, index) => (
        <Tick
          key={index}
          index={index}
          size={size}
          bucket={bucket}
          selected={inSelection(index)}
          dimmed={spotlit && !inSelection(index)}
        />
      ))}

      {/* What is lined up. Drawn outside the recordings, because a plan is
          not a thing that happened. An unresolved time is amber and
          hollow-looking rather than placed as though it were certain. */}
      {ring.plans
        .filter((plan) => plan.at_min !== null)
        .map((plan) => (
          <Marker
            key={plan.task_id}
            size={size}
            minute={plan.at_min as number}
            colour={plan.confident ? colors.accent : colors.warning}
            outset={TICK_MAX + 10}
            diameter={plan.confident ? 7 : 5}
          />
        ))}

      {ring.now_min !== null ? (
        <Marker
          size={size}
          minute={ring.now_min}
          colour={colors.record}
          outset={-9}
          diameter={5}
        />
      ) : null}

      {/* Four anchors. Enough to read the dial at a glance; a label every
          hour would crowd out the thing being looked at. */}
      <HourLabel size={size} minute={0} text="12a" />
      <HourLabel size={size} minute={360} text="6a" />
      <HourLabel size={size} minute={720} text="12p" />
      <HourLabel size={size} minute={1080} text="6p" />

      <View
        pointerEvents="none"
        style={[
          styles.hole,
          {
            left: BAND_INSET + 10,
            top: BAND_INSET + 10,
            width: size - (BAND_INSET + 10) * 2,
            height: size - (BAND_INSET + 10) * 2,
          },
        ]}
      >
        {children}
      </View>

      {/* One transparent layer owns every touch, so `locationX` is always
          relative to the dial and never to whichever tick was hit. */}
      <View style={StyleSheet.absoluteFill} {...responder.panHandlers} />
    </View>
  );
}

function HourLabel({
  size,
  minute,
  text,
}: {
  size: number;
  minute: number;
  text: string;
}) {
  const centre = size / 2;
  const radians = ((minute / 1440) * 360 - 90) * (Math.PI / 180);
  const distance = centre - 14;
  return (
    <Text
      pointerEvents="none"
      style={[
        type.tiny,
        {
          position: 'absolute',
          width: 30,
          textAlign: 'center',
          left: centre + Math.cos(radians) * distance - 15,
          top: centre + Math.sin(radians) * distance - 7,
        },
      ]}
    >
      {text}
    </Text>
  );
}

const styles = themed(() => StyleSheet.create({
  hole: {
    position: 'absolute',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 2,
  },
}));
