/**
 * Your day.
 *
 * The ring is a coverage map, not a time machine - see `ui/DayRing` for why
 * that distinction is the whole design. This screen is the words around it:
 * which day, what the shape adds up to, and what was going on at whatever
 * the user just touched.
 *
 * ## The three questions it answers, in order
 *
 * 1. **Was this day even recorded?** The one the user actually hit, having
 *    asked "what did I do yesterday" and got nothing back with no way to
 *    tell an empty day from a broken app. So the recorded total and the
 *    gaps are the most prominent things here, before any content.
 * 2. **Where was I, and with whom?** Colour is place, and the legend names
 *    it. A stretch whose location was only known for part of it says so,
 *    because "office" covering an hour we had one fix for is a claim we
 *    cannot support.
 * 3. **What was going on then?** A tap gives the stretch: its time, its
 *    place, who was there, and a few of the actual sentences - with the
 *    full conversation one tap further. Nothing on this screen is
 *    paraphrased by a model.
 *
 * ## Why dragging matters
 *
 * People do not remember clock times; they remember sequence and anchors -
 * "after lunch", "before the call". Dragging an arc expresses a window a
 * person could never type, and hands it to chat as an exact filter rather
 * than a phrase to be re-parsed.
 */

import { useRouter } from 'expo-router';
import { useCallback, useMemo, useState } from 'react';
import {
  Pressable,
  ScrollView,
  StyleSheet,
  useWindowDimensions,
  View,
} from 'react-native';
import { Text } from '@/ui/Text';

import { useDay, useDays, useNoticings } from '@/api/hooks';
import type { DayArc, DayRing, DaySummary } from '@/api/types';
import {
  Badge,
  Button,
  Card,
  ErrorBanner,
  Loading,
  Quote,
  Row,
  Screen,
} from '@/ui/components';
import { NoticingsCard } from '@/ui/NoticingsCard';
import {
  arcAtMinute,
  colourForArc,
  DayRingDial,
  minuteLabel,
  placeColours,
  type RingSelection,
} from '@/ui/DayRing';
import { colors, radius, space, type, themed } from '@/ui/theme';

/** A place we only knew for less than this share of a stretch is reported
 *  as partial. Naming it outright would claim more than one fix supports. */
const PLACE_CONFIDENT = 0.6;

function spanLabel(seconds: number): string {
  const total = Math.round(seconds);
  if (total < 60) return `${total}s`;
  const hours = Math.floor(total / 3600);
  const minutes = Math.round((total % 3600) / 60);
  if (hours === 0) return `${minutes}m`;
  return minutes === 0 ? `${hours}h` : `${hours}h ${minutes}m`;
}

/** Parse YYYY-MM-DD as a LOCAL date.
 *
 *  `new Date('2026-11-26')` is parsed as UTC midnight, which lands on the
 *  previous day west of Greenwich. The strip would then be labelled a day
 *  out for anyone in the Americas. */
function localDate(iso: string): Date {
  const [year, month, day] = iso.split('-').map(Number);
  return new Date(year, (month ?? 1) - 1, day ?? 1);
}

function stripLabel(summary: DaySummary, index: number): string {
  if (index === 0) return 'Today';
  if (index === 1) return 'Yest';
  return localDate(summary.date).toLocaleDateString(undefined, {
    weekday: 'short',
  });
}

export default function DayScreen() {
  const router = useRouter();
  const { width } = useWindowDimensions();
  const [date, setDate] = useState<string | null>(null);
  const [selection, setSelection] = useState<RingSelection | null>(null);
  const [focused, setFocused] = useState<DayArc | null>(null);

  const day = useDay(date);
  const strip = useDays(14);
  const noticings = useNoticings();
  const ring = day.data;

  const size = Math.min(width - space.lg * 2, 340);

  const pickMinute = useCallback(
    (minute: number) => {
      if (!ring) return;
      const arc = arcAtMinute(ring, minute);
      if (!arc) {
        // An honest miss: show the moment, say there is nothing there,
        // rather than snapping to whatever was nearest.
        setFocused(null);
        setSelection({ startMin: minute - 5, endMin: minute + 5 });
        return;
      }
      setFocused(arc);
      setSelection({ startMin: arc.start_min, endMin: arc.end_min });
    },
    [ring],
  );

  const pickRange = useCallback((startMin: number, endMin: number) => {
    setFocused(null);
    setSelection({ startMin, endMin });
  }, []);

  const clear = useCallback(() => {
    setFocused(null);
    setSelection(null);
  }, []);

  const changeDay = useCallback((next: string | null) => {
    setDate(next);
    // The selection belonged to the day that is leaving. Keeping it would
    // highlight an unrelated stretch of the new one.
    setFocused(null);
    setSelection(null);
  }, []);

  const askAbout = useCallback(() => {
    if (!ring || !selection) return;
    const from = isoAt(ring, selection.startMin);
    const to = isoAt(ring, selection.endMin);
    router.push({
      pathname: '/chat',
      params: {
        since: from,
        until: to,
        label: `${weekday(ring.date)} ${minuteLabel(
          selection.startMin,
        )}-${minuteLabel(selection.endMin)}`,
      },
    });
  }, [ring, selection, router]);

  return (
    <Screen>
      <ScrollView contentContainerStyle={styles.container}>
        {/* Above the dial on purpose. The ring answers "what happened";
            this answers "what now", and the second is the question people
            actually arrive with. Shown only on today - a noticing is about
            the present, and putting it over last Tuesday would be reading
            the wrong day's news. */}
        {date === null && noticings.data ? (
          <NoticingsCard
            noticings={noticings.data.noticings}
            considered={noticings.data.considered}
            onOpenTask={() => router.push('/(tabs)/tasks')}
            onOpenPerson={() => router.push('/people')}
          />
        ) : null}

        {strip.data ? (
          <DateStrip
            days={strip.data.days}
            selected={date}
            onPick={changeDay}
          />
        ) : null}

        {day.isError ? (
          <ErrorBanner
            message={
              day.error instanceof Error ? day.error.message : 'Could not load'
            }
          />
        ) : null}

        {day.isLoading && !ring ? <Loading label="Reading your day…" /> : null}

        {ring ? (
          <>
            <DayRingDial
              ring={ring}
              size={size}
              selection={selection}
              onPickMinute={pickMinute}
              onPickRange={pickRange}
              onClear={clear}
            >
              <RingCentre ring={ring} selection={selection} focused={focused} />
            </DayRingDial>

            {ring.arcs.length === 0 ? (
              <Card>
                <Text style={type.heading}>Nothing recorded</Text>
                <Text style={[type.dim, { marginTop: space.xs }]}>
                  {ring.is_today
                    ? 'No audio has reached the server for today yet. The ring fills in as you record.'
                    : 'This day has no recordings at all — not a few quiet ones, none. If you were recording, the app was most likely stopped by the phone.'}
                </Text>
              </Card>
            ) : null}

            {selection ? (
              <SelectionCard
                ring={ring}
                selection={selection}
                focused={focused}
                onOpen={(sessionId) =>
                  router.push(`/conversation/${sessionId}`)
                }
                onAsk={askAbout}
                onClear={clear}
              />
            ) : ring.arcs.length > 0 ? (
              <Text style={[type.tiny, styles.hint]}>
                Tap the ring to see what was going on. Drag across it to ask
                about a stretch of time.
              </Text>
            ) : null}

            {ring.places.length > 0 ? (
              <Card>
                <Text style={type.heading}>Where the day went</Text>
                <View style={{ marginTop: space.sm, gap: space.sm }}>
                  {ring.places.map((place, index) => (
                    <Row key={place.key} style={{ gap: space.sm }}>
                      <View
                        style={[
                          styles.swatch,
                          { backgroundColor: placeColourAt(ring, index) },
                        ]}
                      />
                      <Text style={[type.body, { flex: 1 }]}>
                        {place.name}
                      </Text>
                      <Text style={type.dim}>
                        {spanLabel(place.minutes * 60)}
                      </Text>
                    </Row>
                  ))}
                </View>
              </Card>
            ) : null}

            {ring.people.length > 0 ? (
              <Card>
                <Text style={type.heading}>Who the day was with</Text>
                <Row
                  style={{
                    gap: space.xs,
                    flexWrap: 'wrap',
                    marginTop: space.sm,
                  }}
                >
                  {ring.people.map((person) => (
                    <Badge
                      key={`${person.name}-${person.present}`}
                      label={
                        person.present
                          ? person.name
                          : `${person.name} (mentioned)`
                      }
                      color={person.present ? colors.accent : colors.textFaint}
                    />
                  ))}
                </Row>
                {ring.people.some((person) => !person.present) ? (
                  <Text style={[type.tiny, { marginTop: space.sm }]}>
                    Mentioned means talked about, not in the room.
                  </Text>
                ) : null}
              </Card>
            ) : null}

            <Pressable
              onPress={() => router.push('/review')}
              style={styles.weekLink}
            >
              <Text style={[type.body, { color: colors.accent }]}>
                See the whole week
              </Text>
            </Pressable>

            {ring.plans.length > 0 ? (
              <Card>
                <Text style={type.heading}>Lined up</Text>
                <View style={{ marginTop: space.sm, gap: space.sm }}>
                  {ring.plans.map((plan) => (
                    <Row key={plan.task_id} style={{ gap: space.sm }}>
                      <Text
                        style={[
                          type.dim,
                          {
                            // Wide enough for "sometime", which wrapped
                            // onto two lines at 56 and made every undated
                            // row twice as tall as a dated one.
                            width: 72,
                            color: plan.confident
                              ? colors.textDim
                              : colors.warning,
                          },
                        ]}
                      >
                        {plan.at_min === null
                          ? 'no time'
                          : minuteLabel(plan.at_min)}
                      </Text>
                      <Text
                        style={[
                          type.body,
                          {
                            flex: 1,
                            textDecorationLine: plan.done
                              ? 'line-through'
                              : 'none',
                          },
                        ]}
                      >
                        {plan.title}
                      </Text>
                    </Row>
                  ))}
                </View>
                {ring.plans.some((plan) => !plan.confident) ? (
                  <Text
                    style={[
                      type.tiny,
                      { marginTop: space.sm, color: colors.warning },
                    ]}
                  >
                    An amber time was mentioned but not pinned down — it is
                    shown where it might be, not where it is.
                  </Text>
                ) : null}
              </Card>
            ) : null}
          </>
        ) : null}
      </ScrollView>
    </Screen>
  );
}

/** The ISO instant for a local minute of this day.
 *
 *  Built in the DEVICE's zone, which is what the user is experiencing. It
 *  matches the ring's own zone in every normal case; they differ only if the
 *  phone has moved and the stored profile has not caught up, and the window
 *  the user dragged is the one on the screen in front of them. */
function isoAt(ring: DayRing, minute: number): string {
  const base = localDate(ring.date);
  base.setMinutes(base.getMinutes() + Math.round(minute));
  return base.toISOString();
}

function weekday(iso: string): string {
  return localDate(iso).toLocaleDateString(undefined, { weekday: 'short' });
}

function placeColourAt(ring: DayRing, index: number): string {
  const place = ring.places[index];
  const palette = placeColours(ring);
  return palette.get(place.key) ?? colors.textFaint;
}

function RingCentre({
  ring,
  selection,
  focused,
}: {
  ring: DayRing;
  selection: RingSelection | null;
  focused: DayArc | null;
}) {
  if (selection) {
    return (
      <>
        <Text style={styles.centreBig}>
          {minuteLabel(selection.startMin)}
        </Text>
        <Text style={type.dim}>to {minuteLabel(selection.endMin)}</Text>
        {focused?.place_name ? (
          <Text style={[type.tiny, { textAlign: 'center' }]}>
            {focused.place_name}
          </Text>
        ) : null}
      </>
    );
  }

  if (ring.arcs.length === 0) {
    return (
      <>
        <Text style={[styles.centreBig, { color: colors.textFaint }]}>—</Text>
        <Text style={[type.tiny, { textAlign: 'center' }]}>
          nothing recorded
        </Text>
      </>
    );
  }

  return (
    <>
      <Text style={styles.centreBig}>{spanLabel(ring.recorded_s)}</Text>
      <Text style={[type.dim, { textAlign: 'center' }]}>recorded</Text>
      <Text style={[type.tiny, { textAlign: 'center' }]}>
        {ring.session_count} conversation
        {ring.session_count === 1 ? '' : 's'} ·{' '}
        {spanLabel(ring.talk_s)} talking
      </Text>
    </>
  );
}

function DateStrip({
  days,
  selected,
  onPick,
}: {
  days: DaySummary[];
  selected: string | null;
  onPick: (date: string | null) => void;
}) {
  return (
    <ScrollView
      horizontal
      showsHorizontalScrollIndicator={false}
      contentContainerStyle={{ gap: space.xs, paddingVertical: space.xs }}
    >
      {days.map((summary, index) => {
        const isSelected =
          selected === summary.date || (selected === null && index === 0);
        return (
          <Pressable
            key={summary.date}
            onPress={() => onPick(index === 0 ? null : summary.date)}
            style={[styles.chip, isSelected && styles.chipOn]}
          >
            <Text style={[type.tiny, isSelected && { color: colors.text }]}>
              {stripLabel(summary, index)}
            </Text>
            <Text
              style={[
                type.dim,
                { fontSize: 13 },
                isSelected && { color: colors.text },
              ]}
            >
              {localDate(summary.date).getDate()}
            </Text>
            {/* A dot means there is something to look at. No dot is not a
                loading state: it is a day with no audio. */}
            <View
              style={[
                styles.dot,
                {
                  backgroundColor:
                    summary.recorded_s > 0 ? colors.accent : 'transparent',
                },
              ]}
            />
          </Pressable>
        );
      })}
    </ScrollView>
  );
}

function SelectionCard({
  ring,
  selection,
  focused,
  onOpen,
  onAsk,
  onClear,
}: {
  ring: DayRing;
  selection: RingSelection;
  focused: DayArc | null;
  onOpen: (sessionId: string) => void;
  onAsk: () => void;
  onClear: () => void;
}) {
  const touched = useMemo(
    () =>
      ring.arcs.filter(
        (arc) =>
          arc.start_min < selection.endMin && arc.end_min > selection.startMin,
      ),
    [ring.arcs, selection],
  );

  const recorded = touched.reduce((total, arc) => {
    const overlap =
      Math.min(arc.end_min, selection.endMin) -
      Math.max(arc.start_min, selection.startMin);
    return total + Math.max(0, overlap) * 60;
  }, 0);

  if (touched.length === 0) {
    return (
      <Card>
        <Row style={{ justifyContent: 'space-between' }}>
          <Text style={type.heading}>
            {minuteLabel(selection.startMin)}–{minuteLabel(selection.endMin)}
          </Text>
          <Pressable onPress={onClear}>
            <Badge label="clear" color={colors.textFaint} />
          </Pressable>
        </Row>
        <Text style={[type.dim, { marginTop: space.xs }]}>
          Nothing was recorded then. Not quiet — no audio at all.
        </Text>
      </Card>
    );
  }

  const arc = focused ?? (touched.length === 1 ? touched[0] : null);
  const palette = placeColours(ring);

  return (
    <Card>
      <Row style={{ justifyContent: 'space-between' }}>
        <Text style={type.heading}>
          {minuteLabel(selection.startMin)}–{minuteLabel(selection.endMin)}
        </Text>
        <Pressable onPress={onClear}>
          <Badge label="clear" color={colors.textFaint} />
        </Pressable>
      </Row>

      <Row style={{ gap: space.xs, flexWrap: 'wrap', marginTop: space.sm }}>
        {arc?.place_name ? (
          <Badge
            label={
              arc.place_known_s / Math.max(1, arc.wall_s) < PLACE_CONFIDENT
                ? `${arc.place_name} (part of it)`
                : arc.place_name
            }
            color={colourForArc(arc, palette)}
          />
        ) : null}
        {(arc?.people ?? []).map((name) => (
          <Badge key={name} label={name} color={colors.accent} />
        ))}
        {(arc?.mentioned ?? []).map((name) => (
          <Badge
            key={`m-${name}`}
            label={`${name} (mentioned)`}
            color={colors.textFaint}
          />
        ))}
      </Row>

      <Text style={[type.dim, { marginTop: space.sm }]}>
        {spanLabel(recorded)} recorded
        {touched.length > 1
          ? ` across ${touched.length} stretches`
          : ''}
        {arc
          ? ` · ${arc.utterance_count} sentence${
              arc.utterance_count === 1 ? '' : 's'
            }`
          : ''}
      </Text>

      {arc?.continues_before || arc?.continues_after ? (
        <Text style={[type.tiny, { marginTop: space.xs }]}>
          This conversation {arc.continues_before ? 'began the day before' : ''}
          {arc.continues_before && arc.continues_after ? ' and ' : ''}
          {arc.continues_after ? 'ran past midnight' : ''}.
        </Text>
      ) : null}

      {/* The sentences themselves, never a summary of them. */}
      {(arc?.highlights ?? []).length > 0 ? (
        <View style={{ marginTop: space.md, gap: space.sm }}>
          {arc!.highlights.map((moment) => (
            <View key={moment.utterance_id}>
              <Quote text={moment.text} />
              <Text style={type.tiny}>
                {minuteLabel(moment.at_min)}
                {moment.act ? ` · ${moment.act}` : ''}
              </Text>
            </View>
          ))}
        </View>
      ) : arc && arc.utterance_count === 0 ? (
        <Text style={[type.tiny, { marginTop: space.sm }]}>
          Audio was recorded here but no speech came out of it — either it
          was quiet, or it is still being transcribed.
        </Text>
      ) : null}

      <Row style={{ gap: space.sm, marginTop: space.md }}>
        <Button title="Ask about this" onPress={onAsk} />
        {arc ? (
          <Button
            title="Open it"
            variant="secondary"
            onPress={() => onOpen(arc.session_id)}
          />
        ) : null}
      </Row>
    </Card>
  );
}

const styles = themed(() => StyleSheet.create({
  container: { padding: space.lg, gap: space.md, paddingBottom: space.xxl },
  hint: { textAlign: 'center' },
  centreBig: {
    fontSize: 30,
    fontWeight: '300',
    color: colors.text,
    fontVariant: ['tabular-nums'],
  },
  swatch: { width: 10, height: 10, borderRadius: 5 },
  chip: {
    minWidth: 48,
    alignItems: 'center',
    gap: 2,
    paddingVertical: space.sm,
    paddingHorizontal: space.sm,
    borderRadius: radius.sm,
    borderWidth: 1,
    borderColor: colors.border,
    backgroundColor: colors.surface,
  },
  chipOn: { borderColor: colors.accent, backgroundColor: colors.surfaceAlt },
  weekLink: {
    alignItems: 'center',
    paddingVertical: space.md,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: radius.sm,
  },
  dot: { width: 5, height: 5, borderRadius: 3, marginTop: 2 },
}));
