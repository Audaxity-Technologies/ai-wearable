/**
 * The plan: what is on each day, and where nothing is.
 *
 * A list and not a grid of hours, because the question is "when am I free?"
 * and a list can answer it in words: each gap is a row you can read, and tap
 * to put something in.
 */

import { useRouter } from 'expo-router';
import { useState } from 'react';
import { RefreshControl, ScrollView, StyleSheet, View } from 'react-native';

import { allowCalendar } from '@/actions/calendar';
import { dayLabel } from '@/actions/carryOut';
import { addDays, asStored } from '@/actions/when';
import { Button, ErrorBanner, Loading } from '@/ui/components';
import { Icon } from '@/ui/Icon';
import { Tap } from '@/ui/motion';
import { Text } from '@/ui/Text';
import { alpha, colors, font, radius, space, themed, type } from '@/ui/theme';
import {
  allDayOn,
  anyTime,
  clashesWith,
  gapsOn,
  lengthSaid,
  nextDay,
  onDay,
  spanSaid,
  timeSaid,
  type PlanEntry,
} from './plan';
import { usePlan } from './usePlan';

const WEEK = 7;

const TINT = (): Record<PlanEntry['kind'], string> => ({
  task: colors.mint,
  reminder: colors.butter,
  event: colors.sky,
});

function Days({
  first,
  date,
  entries,
  onPick,
  onTurn,
}: {
  first: string;
  date: string;
  entries: PlanEntry[];
  onPick: (date: string) => void;
  onTurn: (days: number) => void;
}) {
  const canGoBack = first > addDays(0);
  return (
    <View style={styles.strip}>
      <Tap
        accessibilityLabel="The week before"
        disabled={!canGoBack}
        onPress={() => onTurn(-WEEK)}
        style={styles.turn}
      >
        <Icon name="chevron_left" size={22} color={canGoBack ? colors.textDim : colors.border} />
      </Tap>
      {Array.from({ length: WEEK }, (_, i) => nextDay(first, i)).map((d) => {
        const on = d === date;
        const [y, m, n] = d.split('-').map(Number);
        const things = onDay(entries, d);
        const clash = things.some((e) => clashesWith(e, entries).length > 0);
        return (
          <Tap
            key={d}
            accessibilityRole="tab"
            accessibilityState={{ selected: on }}
            accessibilityLabel={`${dayLabel(d)}, ${things.length} booked${clash ? ', something overlaps' : ''}`}
            onPress={() => onPick(d)}
            style={[styles.day, on ? { backgroundColor: colors.ink } : null]}
          >
            <Text style={[styles.dayName, on ? { color: colors.onInk } : null]}>
              {new Date(y, m - 1, n).toLocaleDateString('en-IN', { weekday: 'short' }).slice(0, 2)}
            </Text>
            <Text style={[styles.dayNumber, on ? { color: colors.onInk } : null]}>{n}</Text>
            <View
              style={[
                styles.dot,
                { backgroundColor: clash ? colors.coral : things.length > 0 ? colors.mint : 'transparent' },
              ]}
            />
          </Tap>
        );
      })}
      <Tap accessibilityLabel="The week after" onPress={() => onTurn(WEEK)} style={styles.turn}>
        <Icon name="chevron_right" size={22} color={colors.textDim} />
      </Tap>
    </View>
  );
}

function Thing({ entry, clashes, onOpen }: { entry: PlanEntry; clashes: PlanEntry[]; onOpen?: () => void }) {
  const from = [
    entry.kind === 'task' ? 'Task' : entry.kind === 'reminder' ? 'Reminder' : 'Calendar',
    entry.kind !== 'event' && entry.inCalendar ? 'in your calendar' : '',
    entry.free ? 'marked as free' : '',
    entry.guessed ? 'length is a guess' : lengthSaid((entry.end - entry.start) / 60_000),
  ].filter(Boolean);
  const body = (
    <>
      <View style={[styles.bar, { backgroundColor: TINT()[entry.kind] }]} />
      <View style={{ flex: 1, gap: 2 }}>
        <Text style={styles.time}>{entry.guessed ? timeSaid(entry.start) : spanSaid(entry)}</Text>
        <Text style={styles.title}>{entry.title}</Text>
        <Text style={type.dim}>{from.join(' · ')}</Text>
        {clashes.length > 0 ? (
          <View style={styles.clash}>
            <Icon name="event_busy" size={16} color={colors.warning} />
            <Text style={styles.clashText}>
              Overlaps {clashes.map((e) => `“${e.title}”`).slice(0, 2).join(' and ')}
              {clashes.length > 2 ? ` and ${clashes.length - 2} more` : ''}
            </Text>
          </View>
        ) : null}
      </View>
      {onOpen ? <Icon name="edit" size={18} color={colors.textFaint} /> : null}
    </>
  );
  return onOpen ? (
    <Tap accessibilityRole="button" accessibilityHint={entry.task ? 'Change or remove it' : 'Remove it'} onPress={onOpen} style={styles.thing}>
      {body}
    </Tap>
  ) : (
    <View style={styles.thing}>{body}</View>
  );
}

export function PlanView({ day }: { day?: string }) {
  const router = useRouter();
  const today = addDays(0);
  const start = day && day > today ? day : today;
  // The week from today when the day is in it, so today stays in sight.
  const [first, setFirst] = useState(start < nextDay(today, WEEK) ? today : start);
  const [date, setDate] = useState(start);
  // Another week, so that a clash on the last day has somewhere to go.
  const { entries, tasks, calendar } = usePlan(first, WEEK * 2);

  if (tasks.isLoading || calendar.isLoading) return <Loading />;

  const things = onDay(entries, date);
  const gaps = gapsOn(entries, date);
  const loose = anyTime(tasks.data ?? [], date);
  const allDay = allDayOn(calendar.data?.events ?? [], date);
  const rows = [
    ...things.map((entry) => ({ at: entry.start, entry })),
    ...gaps.map((gap) => ({ at: gap.start, gap })),
  ].sort((a, b) => a.at - b.at);
  const open = ({ task, action }: Pick<PlanEntry, 'task' | 'action'>) =>
    task || action
      ? () => router.push(task ? `/plan-item?id=${task.id}` : `/plan-item?reminder=${action!.id}`)
      : undefined;

  return (
    <ScrollView
      contentContainerStyle={styles.container}
      refreshControl={
        <RefreshControl
          refreshing={tasks.isFetching || calendar.isFetching}
          onRefresh={() => {
            void tasks.refetch();
            void calendar.refetch();
          }}
          tintColor={colors.textDim}
        />
      }
    >
      <View style={styles.column}>
        <Days
          first={first}
          date={date}
          entries={entries}
          onPick={setDate}
          onTurn={(days) => {
            const next = nextDay(first, days);
            setFirst(next < addDays(0) ? addDays(0) : next);
            setDate(next < addDays(0) ? addDays(0) : next);
          }}
        />

        {tasks.isError ? (
          <ErrorBanner message={String(tasks.error)} onRetry={() => void tasks.refetch()} />
        ) : null}
        {calendar.isError ? (
          <ErrorBanner message="Your calendar could not be read." onRetry={() => void calendar.refetch()} />
        ) : null}
        {calendar.data?.state === 'off' ? (
          <View style={styles.ask}>
            <Text style={styles.askTitle}>Your calendar isn’t shown yet</Text>
            <Text style={type.dim}>
              With it, meetings you made elsewhere count as busy. What is in it stays on this phone. If you ask aloud, only the busy times are used, never the names.
            </Text>
            <Button
              title="Show my calendar"
              onPress={() => void allowCalendar().then(() => calendar.refetch())}
              style={{ marginTop: space.sm }}
            />
          </View>
        ) : null}

        <Text style={type.heading}>{date === addDays(0) ? 'Today' : dayLabel(date)}</Text>

        {loose.length + allDay.length > 0 ? (
          <View style={{ gap: space.sm }}>
            <Text style={type.label}>Any time that day</Text>
            <View style={styles.looseRow}>
              {allDay.map((e) => (
                <View key={`${e.id}-${e.begin}`} style={[styles.loose, { backgroundColor: alpha(colors.sky, 0.3) }]}>
                  <Text style={styles.looseText}>{e.title || 'All day'}</Text>
                </View>
              ))}
              {loose.map((task) => (
                <Tap
                  key={task.id}
                  accessibilityRole="button"
                  accessibilityLabel={`${task.title}. Give it a time`}
                  onPress={open({ task })}
                  style={styles.loose}
                >
                  <Icon name="add_alarm" size={16} color={colors.textDim} />
                  <Text style={styles.looseText}>{task.title}</Text>
                </Tap>
              ))}
            </View>
          </View>
        ) : null}

        {rows.length === 0 ? <Text style={type.dim}>Nothing left today.</Text> : null}
        {rows.map((row) =>
          'entry' in row ? (
            <Thing
              key={row.entry.key}
              entry={row.entry}
              clashes={clashesWith(row.entry, entries)}
              onOpen={open(row.entry)}
            />
          ) : (
            <Tap
              key={`gap-${row.gap.start}`}
              accessibilityRole="button"
              accessibilityLabel={`Nothing booked, ${spanSaid(row.gap)}. Add something`}
              onPress={() => {
                const at = new Date(row.gap.start);
                router.push(
                  `/plan-item?date=${date}&time=${asStored({ hour: at.getHours(), minute: at.getMinutes() })}`,
                );
              }}
              style={styles.gap}
            >
              <View style={{ flex: 1 }}>
                <Text style={styles.time}>{spanSaid(row.gap)}</Text>
                <Text style={type.dim}>
                  Nothing booked · {lengthSaid((row.gap.end - row.gap.start) / 60_000)}
                </Text>
              </View>
              <Icon name="add" size={20} color={colors.textDim} />
            </Tap>
          ),
        )}

        <Text style={type.tiny}>
          {calendar.data?.state === 'on'
            ? 'From your phone’s calendar and your tasks here. Anything you only told someone else is not in it.'
            : 'From your tasks here. Your calendar is not part of it.'}
        </Text>
      </View>
    </ScrollView>
  );
}

const styles = themed(() =>
  StyleSheet.create({
    container: { paddingHorizontal: space.lg, paddingTop: space.sm, paddingBottom: space.xxl },
    column: { width: '100%', maxWidth: 720, alignSelf: 'center', gap: space.md },
    strip: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' },
    turn: { width: 28, height: 48, alignItems: 'center', justifyContent: 'center' },
    day: { width: 40, alignItems: 'center', paddingVertical: space.sm, gap: 3, borderRadius: 20 },
    dayName: { fontSize: 11, fontWeight: '600', color: colors.textDim },
    dayNumber: { fontFamily: font.display, fontSize: 17, color: colors.text },
    dot: { width: 6, height: 6, borderRadius: 3 },
    ask: { padding: space.md, gap: space.xs, borderRadius: radius.lg, backgroundColor: colors.surface },
    askTitle: { fontSize: 15, lineHeight: 21, fontWeight: '600', color: colors.text },
    looseRow: { flexDirection: 'row', flexWrap: 'wrap', gap: space.sm },
    loose: {
      flexDirection: 'row',
      alignItems: 'center',
      gap: 6,
      minHeight: 40,
      maxWidth: '100%',
      paddingHorizontal: space.md,
      paddingVertical: space.sm,
      borderRadius: radius.lg,
      backgroundColor: colors.surface,
    },
    looseText: { fontSize: 14, lineHeight: 19, color: colors.text, flexShrink: 1 },
    thing: {
      flexDirection: 'row',
      alignItems: 'center',
      gap: space.md,
      padding: space.md,
      borderRadius: radius.lg,
      backgroundColor: colors.surface,
    },
    bar: { width: 5, alignSelf: 'stretch', borderRadius: 3 },
    time: { fontSize: 13, lineHeight: 18, fontWeight: '600', color: colors.textDim },
    title: { fontSize: 16, lineHeight: 22, fontWeight: '600', color: colors.text },
    clash: { flexDirection: 'row', alignItems: 'flex-start', gap: 6, marginTop: space.xs },
    clashText: { flex: 1, fontSize: 13, lineHeight: 18, fontWeight: '600', color: colors.warning },
    gap: {
      flexDirection: 'row',
      alignItems: 'center',
      minHeight: 56,
      paddingHorizontal: space.md,
      paddingVertical: space.sm,
      borderRadius: radius.lg,
      borderWidth: 1,
      borderStyle: 'dashed',
      borderColor: colors.line,
    },
  }),
);
