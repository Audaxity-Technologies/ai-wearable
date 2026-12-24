/**
 * The Lifeline tab: how your day went, and every day before it.
 *
 * Four lenses on one control: Today (live, refreshing while you record),
 * Yesterday, a Calendar of days, and Life, every day since the first
 * recording. A day opens to its line of conversations, and today ends with
 * "Close the day": what you promised, what got decided, and what carries
 * into tomorrow.
 *
 * This one screen replaces the old day ring, "What happened" and the
 * week review as the way to look back.
 */

import { useLocalSearchParams, useRouter } from 'expo-router';
import { useMemo, useState } from 'react';
import { RefreshControl, ScrollView, StyleSheet, View } from 'react-native';
import Animated, { FadeIn, LinearTransition } from 'react-native-reanimated';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { useDayRecap, useLife, useLifeline } from '@/api/hooks';
import type { LifeDay, LifelineDay } from '@/api/types';
import { EmptyState, ErrorBanner, Loading } from '@/ui/components';
import { Icon } from '@/ui/Icon';
import { LifelineView, talkTime } from '@/ui/Lifeline';
import { Appear, Tap } from '@/ui/motion';
import { Text } from '@/ui/Text';
import { alpha, colors, font, radius, space, themed } from '@/ui/theme';

type Lens = 'today' | 'yesterday' | 'calendar' | 'life';

/** Local calendar date as YYYY-MM-DD. */
function iso(d: Date): string {
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${d.getFullYear()}-${m}-${day}`;
}

function parse(date: string): Date {
  const [y, m, d] = date.split('-').map(Number);
  return new Date(y, m - 1, d);
}

function addDays(date: string, n: number): string {
  const d = parse(date);
  d.setDate(d.getDate() + n);
  return iso(d);
}

function longDate(date: string): string {
  return parse(date).toLocaleDateString('en-IN', {
    weekday: 'long',
    day: 'numeric',
    month: 'long',
  });
}

/** Warmer means more happened. Empty days stay quiet, not alarming. */
function heat(talks: number): string {
  if (talks <= 0) return colors.surfaceAlt;
  if (talks === 1) return alpha(colors.mint, 0.7);
  if (talks <= 3) return colors.mint;
  if (talks <= 5) return colors.butter;
  return colors.coral;
}

function plural(n: number, one: string, many = `${one}s`): string {
  return `${n} ${n === 1 ? one : many}`;
}

// --- pieces -------------------------------------------------------------

function LensBar({ lens, onLens }: { lens: Lens; onLens: (l: Lens) => void }) {
  const lenses: { key: Lens; label: string }[] = [
    { key: 'today', label: 'Today' },
    { key: 'yesterday', label: 'Yesterday' },
    { key: 'calendar', label: 'Calendar' },
    { key: 'life', label: 'Life' },
  ];
  return (
    <View style={styles.lensBar}>
      {lenses.map(({ key, label }) => {
        const on = lens === key;
        return (
          <Tap
            key={key}
            accessibilityRole="tab"
            accessibilityState={{ selected: on }}
            onPress={() => onLens(key)}
            style={[styles.lens, on && styles.lensOn]}
          >
            {key === 'today' && on ? <View style={styles.liveDot} /> : null}
            <Text style={[styles.lensText, on && styles.lensTextOn]}>{label}</Text>
          </Tap>
        );
      })}
    </View>
  );
}

/** Seven days around the one shown, with a dot under days that have talks. */
function WeekStrip({
  date,
  today,
  byDate,
  onPick,
}: {
  date: string;
  today: string;
  byDate: Map<string, LifeDay>;
  onPick: (date: string) => void;
}) {
  // End the strip at today when it is close, so the future is never shown.
  const end = addDays(date, 3) > today ? today : addDays(date, 3);
  const days = Array.from({ length: 7 }, (_, i) => addDays(end, i - 6));
  return (
    <View style={styles.week}>
      {days.map((d) => {
        const on = d === date;
        const talks = byDate.get(d)?.talks ?? 0;
        const parsed = parse(d);
        return (
          <Tap key={d} onPress={() => onPick(d)} style={[styles.weekDay, on && styles.weekDayOn]}>
            <Text style={[styles.weekName, on && { color: colors.onInk }]}>
              {parsed.toLocaleDateString('en-IN', { weekday: 'short' }).slice(0, 2).toUpperCase()}
            </Text>
            <Text style={[styles.weekNum, on && { color: colors.onInk }]}>{parsed.getDate()}</Text>
            <View
              style={[
                styles.weekDot,
                { backgroundColor: talks ? (on ? colors.coral : colors.coral) : 'transparent' },
              ]}
            />
          </Tap>
        );
      })}
    </View>
  );
}

/** "Today you had 3 talks, made 2 promises…" with each number on a pastel. */
function HeroLine({ day }: { day: LifelineDay }) {
  const when = day.is_today ? 'Today' : 'That day';
  if (!day.branches.length) {
    return (
      <Text style={styles.hero}>
        {day.is_today ? 'Nothing recorded yet today. ' : 'Nothing was recorded that day. '}
        <Text style={styles.heroSoft}>
          {day.is_today ? 'Tap record on Home and your line starts growing.' : 'A quiet one.'}
        </Text>
      </Text>
    );
  }
  const mark = (label: string, tint: string) => (
    <Text style={[styles.mark, { backgroundColor: tint }]}> {label} </Text>
  );
  return (
    <Text style={styles.hero}>
      {when} you had {mark(plural(day.talks, 'talk'), colors.lilac)}
      {day.promises ? <>, made {mark(plural(day.promises, 'promise'), colors.mint)}</> : null}
      {day.decisions ? (
        <>
          {' '}
          and decided {mark(plural(day.decisions, 'thing'), colors.butter)}
        </>
      ) : null}
      {day.people.length ? (
        <>
          , with {mark(day.people.slice(0, 2).join(' & '), colors.pink)}
        </>
      ) : null}
      .
    </Text>
  );
}

function Tiles({ day }: { day: LifelineDay }) {
  const tiles = [
    { label: 'Talk time', value: talkTime(day.talk_s), tint: colors.sky, icon: 'graphic_eq' as const },
    { label: 'Promises', value: String(day.promises), tint: colors.mint, icon: 'handshake' as const },
    { label: 'People', value: String(day.people.length), tint: colors.pink, icon: 'person' as const },
  ];
  return (
    <View style={styles.tiles}>
      {tiles.map((t, i) => (
        <Appear key={t.label} index={i} style={[styles.tile, { backgroundColor: t.tint }]}>
          <Icon name={t.icon} size={18} color={colors.onPastel} />
          <Text style={styles.tileValue}>{t.value}</Text>
          <Text style={styles.tileLabel}>{t.label}</Text>
        </Appear>
      ))}
    </View>
  );
}

/** The evening ritual: what this day leaves you with. */
function CloseTheDay({ date }: { date: string | null }) {
  const [open, setOpen] = useState(false);
  const recap = useDayRecap(date, open);
  const data = open ? recap.data : undefined;
  return (
    <Animated.View layout={LinearTransition.duration(180)} style={styles.close}>
      <Tap onPress={() => setOpen(!open)} style={styles.closeHead}>
        <View style={styles.closeIcon}>
          <Icon name="bedtime" size={20} color={colors.onPastel} />
        </View>
        <View style={{ flex: 1 }}>
          <Text style={styles.closeTitle}>Close the day</Text>
          <Text style={styles.closeSub}>What you promised, decided, and carry into tomorrow</Text>
        </View>
        <Icon name={open ? 'expand_less' : 'expand_more'} size={22} color={colors.onInk} />
      </Tap>
      {open ? (
        <Animated.View entering={FadeIn.duration(300)} style={styles.closeBody}>
          {recap.isLoading ? <Loading /> : null}
          {data ? (
            <>
              {[
                { title: 'You promised', rows: data.commitments, tint: colors.mint },
                { title: 'Decided', rows: data.decisions, tint: colors.butter },
                { title: 'You were asked', rows: data.asks, tint: colors.sky },
              ].map((group) =>
                group.rows.length ? (
                  <View key={group.title} style={{ gap: 6 }}>
                    <Text style={styles.closeGroup}>{group.title}</Text>
                    {group.rows.map((row, i) => (
                      <View key={`${row.title}-${i}`} style={styles.closeRow}>
                        <View style={[styles.closeBullet, { backgroundColor: group.tint }]} />
                        <Text style={styles.closeText}>{row.title}</Text>
                      </View>
                    ))}
                  </View>
                ) : null,
              )}
              {data.still_open.length ? (
                <View style={{ gap: 6 }}>
                  <Text style={styles.closeGroup}>Carries into tomorrow</Text>
                  {data.still_open.map((title, i) => (
                    <View key={`${title}-${i}`} style={styles.closeRow}>
                      <Icon name="arrow_forward" size={16} color={colors.coral} />
                      <Text style={styles.closeText}>{title}</Text>
                    </View>
                  ))}
                </View>
              ) : null}
              {!data.commitments.length && !data.decisions.length && !data.asks.length && !data.still_open.length ? (
                <Text style={styles.closeSub}>Nothing left hanging. A clean close.</Text>
              ) : null}
            </>
          ) : null}
        </Animated.View>
      ) : null}
    </Animated.View>
  );
}

function MonthGrid({
  byDate,
  today,
  onPick,
}: {
  byDate: Map<string, LifeDay>;
  today: string;
  onPick: (date: string) => void;
}) {
  const [cursor, setCursor] = useState(() => {
    const d = parse(today);
    return new Date(d.getFullYear(), d.getMonth(), 1);
  });
  const first = new Date(cursor.getFullYear(), cursor.getMonth(), 1);
  const daysIn = new Date(cursor.getFullYear(), cursor.getMonth() + 1, 0).getDate();
  const lead = (first.getDay() + 6) % 7; // weeks start on Monday
  const cells: (string | null)[] = [
    ...Array.from({ length: lead }, () => null),
    ...Array.from({ length: daysIn }, (_, i) => iso(new Date(cursor.getFullYear(), cursor.getMonth(), i + 1))),
  ];
  const month = cursor.toLocaleDateString('en-IN', { month: 'long', year: 'numeric' });
  const shift = (n: number) => setCursor(new Date(cursor.getFullYear(), cursor.getMonth() + n, 1));
  const monthTalks = cells.reduce((sum, d) => sum + (d ? byDate.get(d)?.talks ?? 0 : 0), 0);

  return (
    <Animated.View entering={FadeIn.duration(180)} style={styles.panel}>
      <View style={styles.monthHead}>
        <Tap onPress={() => shift(-1)} style={styles.roundBtn}>
          <Icon name="chevron_left" size={22} color={colors.text} />
        </Tap>
        <View style={{ alignItems: 'center' }}>
          <Text style={styles.monthTitle}>{month}</Text>
          <Text style={styles.monthSub}>{plural(monthTalks, 'talk')}</Text>
        </View>
        <Tap
          onPress={() => shift(1)}
          disabled={iso(new Date(cursor.getFullYear(), cursor.getMonth() + 1, 1)) > today}
          style={styles.roundBtn}
        >
          <Icon name="chevron_right" size={22} color={colors.text} />
        </Tap>
      </View>
      <View style={styles.gridRow}>
        {['M', 'T', 'W', 'T', 'F', 'S', 'S'].map((d, i) => (
          <Text key={`${d}${i}`} style={styles.dow}>
            {d}
          </Text>
        ))}
      </View>
      <View style={styles.grid}>
        {cells.map((d, i) => {
          if (!d) return <View key={`pad-${i}`} style={styles.cell} />;
          const talks = byDate.get(d)?.talks ?? 0;
          const future = d > today;
          return (
            <View key={d} style={styles.cell}>
              <Tap
                disabled={future}
                onPress={() => onPick(d)}
                style={[
                  styles.cellDot,
                  { backgroundColor: future ? 'transparent' : heat(talks) },
                  d === today && styles.cellToday,
                ]}
              >
                <Text
                  style={[
                    styles.cellNum,
                    { color: future ? colors.textFaint : talks ? colors.onPastel : colors.textDim },
                  ]}
                >
                  {parse(d).getDate()}
                </Text>
              </Tap>
            </View>
          );
        })}
      </View>
      <Legend />
    </Animated.View>
  );
}

function Legend() {
  return (
    <View style={styles.legend}>
      <Text style={styles.legendText}>quiet</Text>
      {[0, 1, 2, 4, 6].map((n) => (
        <View key={n} style={[styles.legendDot, { backgroundColor: heat(n) }]} />
      ))}
      <Text style={styles.legendText}>busy</Text>
    </View>
  );
}

/** Every day since the first recording, a row of dots per month. */
function LifeGrid({
  days,
  first,
  onPick,
}: {
  days: LifeDay[];
  first: string | null;
  onPick: (date: string) => void;
}) {
  const months = useMemo(() => {
    const out: { key: string; label: string; days: LifeDay[] }[] = [];
    for (const day of days) {
      const key = day.date.slice(0, 7);
      let month = out[out.length - 1];
      if (!month || month.key !== key) {
        month = {
          key,
          label: parse(day.date).toLocaleDateString('en-IN', { month: 'short', year: 'numeric' }),
          days: [],
        };
        out.push(month);
      }
      month.days.push(day);
    }
    return out.reverse();
  }, [days]);
  const totals = days.reduce(
    (acc, d) => ({
      talks: acc.talks + d.talks,
      promises: acc.promises + d.promises,
      talk_s: acc.talk_s + d.talk_s,
      active: acc.active + (d.talks ? 1 : 0),
    }),
    { talks: 0, promises: 0, talk_s: 0, active: 0 },
  );

  if (!first) {
    return <EmptyState icon="timeline" tint={colors.lilac} title="Your life starts with one recording" detail="Record a conversation and day one appears here." />;
  }
  return (
    <Animated.View entering={FadeIn.duration(180)} style={{ gap: space.md }}>
      <Text style={styles.hero}>
        Since <Text style={[styles.mark, { backgroundColor: colors.peach }]}> {longDate(first)} </Text>, {plural(totals.talks, 'talk')} over{' '}
        {plural(totals.active, 'day')}, and {plural(totals.promises, 'promise')} made.
      </Text>
      <View style={styles.tiles}>
        {[
          { label: 'Days lived', value: String(days.length), tint: colors.peach },
          { label: 'Talk time', value: talkTime(totals.talk_s), tint: colors.sky },
          { label: 'Promises', value: String(totals.promises), tint: colors.mint },
        ].map((t, i) => (
          <Appear key={t.label} index={i} style={[styles.tile, { backgroundColor: t.tint }]}>
            <Text style={styles.tileValue}>{t.value}</Text>
            <Text style={styles.tileLabel}>{t.label}</Text>
          </Appear>
        ))}
      </View>
      <View style={styles.panel}>
        {months.map((month, mi) => (
          <Appear key={month.key} index={mi} style={styles.lifeMonth}>
            <Text style={styles.lifeLabel}>{month.label}</Text>
            <View style={styles.lifeDots}>
              {month.days.map((d) => (
                <Tap key={d.date} onPress={() => onPick(d.date)}>
                  <View style={[styles.lifeDot, { backgroundColor: heat(d.talks) }]} />
                </Tap>
              ))}
            </View>
          </Appear>
        ))}
        <Legend />
      </View>
    </Animated.View>
  );
}

// --- the screen ---------------------------------------------------------

export default function LifelineScreen() {
  const router = useRouter();
  const insets = useSafeAreaInsets();
  const [lens, setLens] = useState<Lens>('today');
  const [picked, setPicked] = useState<string | null>(null);

  const today = iso(new Date());
  const date =
    lens === 'today' ? null : lens === 'yesterday' ? addDays(today, -1) : picked;
  const showDay = lens === 'today' || lens === 'yesterday' || (lens === 'calendar' && picked !== null);

  const day = useLifeline(date, showDay);
  const life = useLife();
  const byDate = useMemo(
    () => new Map((life.data?.days ?? []).map((d) => [d.date, d])),
    [life.data],
  );

  const pick = (d: string) => {
    if (d === today) {
      setLens('today');
      setPicked(null);
    } else if (d === addDays(today, -1)) {
      setLens('yesterday');
      setPicked(null);
    } else {
      setLens('calendar');
      setPicked(d);
    }
  };
  // Sent here for one day, from a square on the profile page. `at` tells a
  // second visit for the same day from this one drawn again.
  const { date: asked, at } = useLocalSearchParams<{ date?: string; at?: string }>();
  const [answered, setAnswered] = useState<string | undefined>();
  if (asked && at !== answered) {
    setAnswered(at);
    pick(asked);
  }
  const onLens = (l: Lens) => {
    setLens(l);
    setPicked(null);
  };

  const shownDate = date ?? today;
  const refreshing = (showDay && day.isRefetching) || life.isRefetching;

  return (
    <ScrollView
      style={styles.screen}
      contentContainerStyle={[styles.content, { paddingTop: insets.top + space.lg }]}
      refreshControl={
        <RefreshControl
          refreshing={refreshing}
          tintColor={colors.text}
          onRefresh={() => {
            void life.refetch();
            if (showDay) void day.refetch();
          }}
        />
      }
    >
      <View style={styles.header}>
        <View>
          <Text style={styles.kicker}>{showDay ? longDate(shownDate) : lens === 'life' ? 'Every day so far' : 'Pick a day'}</Text>
          <Text style={styles.title}>Lifeline</Text>
        </View>
        <View style={styles.headerIcon}>
          <Icon name="timeline" size={24} color={colors.onPastel} />
        </View>
      </View>

      <LensBar lens={lens} onLens={onLens} />

      {showDay ? (
        <>
          <WeekStrip date={shownDate} today={today} byDate={byDate} onPick={pick} />
          {day.error ? <ErrorBanner message={(day.error as Error).message} /> : null}
          {day.isLoading ? <Loading label="Drawing your day…" /> : null}
          {day.data ? (
            <Animated.View key={shownDate} entering={FadeIn.duration(300)} style={{ gap: space.lg }}>
              <HeroLine day={day.data} />
              {day.data.branches.length ? <Tiles day={day.data} /> : null}
              <View style={styles.lineWrap}>
                <LifelineView
                  day={day.data}
                  onOpen={(id) => router.push(`/conversation/${id}`)}
                />
              </View>
              {day.data.branches.length ? <CloseTheDay date={date} /> : null}
            </Animated.View>
          ) : null}
          {lens === 'calendar' ? (
            <Tap onPress={() => setPicked(null)} style={styles.back}>
              <Icon name="calendar_month" size={18} color={colors.text} />
              <Text style={styles.backText}>Back to the calendar</Text>
            </Tap>
          ) : null}
        </>
      ) : lens === 'calendar' ? (
        <MonthGrid byDate={byDate} today={today} onPick={pick} />
      ) : life.isLoading ? (
        <Loading />
      ) : (
        <LifeGrid days={life.data?.days ?? []} first={life.data?.first ?? null} onPick={pick} />
      )}
    </ScrollView>
  );
}

const styles = themed(() =>
  StyleSheet.create({
    screen: { flex: 1, backgroundColor: colors.bg },
    content: { padding: space.lg, gap: space.lg, paddingBottom: space.xxl },
    header: { flexDirection: 'row', alignItems: 'flex-end', justifyContent: 'space-between' },
    kicker: { fontSize: 13, color: colors.textDim, fontWeight: '500' },
    title: {
      fontFamily: font.displayHeavy,
      fontSize: 40,
      lineHeight: 44,
      letterSpacing: -1.2,
      color: colors.text,
    },
    headerIcon: {
      width: 48,
      height: 48,
      borderRadius: 24,
      backgroundColor: colors.lilac,
      alignItems: 'center',
      justifyContent: 'center',
    },
    lensBar: {
      flexDirection: 'row',
      backgroundColor: colors.surfaceAlt,
      borderRadius: radius.pill,
      padding: 4,
    },
    lens: {
      flex: 1,
      flexDirection: 'row',
      gap: 6,
      alignItems: 'center',
      justifyContent: 'center',
      paddingVertical: 10,
      borderRadius: radius.pill,
    },
    lensOn: { backgroundColor: colors.ink },
    lensText: { fontSize: 13.5, fontWeight: '600', color: colors.textDim },
    lensTextOn: { color: colors.onInk },
    liveDot: { width: 7, height: 7, borderRadius: 4, backgroundColor: colors.coral },
    week: { flexDirection: 'row', justifyContent: 'space-between' },
    weekDay: {
      width: 44,
      alignItems: 'center',
      paddingVertical: 10,
      borderRadius: 22,
      gap: 4,
    },
    weekDayOn: { backgroundColor: colors.ink },
    weekName: { fontSize: 11, fontWeight: '600', color: colors.textFaint, letterSpacing: 0.5 },
    weekNum: { fontFamily: font.display, fontSize: 18, color: colors.text },
    weekDot: { width: 6, height: 6, borderRadius: 3 },
    hero: { fontFamily: font.serif, fontSize: 30, lineHeight: 38, color: colors.text },
    heroSoft: { color: colors.textDim },
    mark: { color: colors.onPastel, borderRadius: 8 },
    tiles: { flexDirection: 'row', gap: space.sm },
    tile: { flex: 1, borderRadius: radius.lg, padding: space.md, gap: 2, minHeight: 96, justifyContent: 'flex-end' },
    tileValue: { fontFamily: font.displayHeavy, fontSize: 26, color: colors.onPastel, letterSpacing: -0.5 },
    tileLabel: { fontSize: 12, fontWeight: '500', color: alpha(colors.onPastel, 0.7) },
    lineWrap: { marginLeft: -4 },
    close: { backgroundColor: colors.ink, borderRadius: radius.xl, overflow: 'hidden' },
    closeHead: { flexDirection: 'row', alignItems: 'center', gap: space.md, padding: space.lg },
    closeIcon: {
      width: 42,
      height: 42,
      borderRadius: 21,
      backgroundColor: colors.lilac,
      alignItems: 'center',
      justifyContent: 'center',
    },
    closeTitle: { fontFamily: font.display, fontSize: 19, color: colors.onInk },
    closeSub: { fontSize: 12.5, color: alpha(colors.onInk, 0.6), marginTop: 2 },
    closeBody: { paddingHorizontal: space.lg, paddingBottom: space.lg, gap: space.lg },
    closeGroup: {
      fontSize: 11.5,
      fontWeight: '600',
      letterSpacing: 1.2,
      textTransform: 'uppercase',
      color: alpha(colors.onInk, 0.55),
    },
    closeRow: { flexDirection: 'row', alignItems: 'center', gap: space.sm },
    closeBullet: { width: 10, height: 10, borderRadius: 5 },
    closeText: { flex: 1, fontSize: 15, color: colors.onInk },
    panel: { backgroundColor: colors.surface, borderRadius: radius.xl, padding: space.lg, gap: space.md },
    monthHead: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' },
    monthTitle: { fontFamily: font.display, fontSize: 20, color: colors.text },
    monthSub: { fontSize: 12, color: colors.textDim },
    roundBtn: {
      width: 40,
      height: 40,
      borderRadius: 20,
      backgroundColor: colors.surfaceAlt,
      alignItems: 'center',
      justifyContent: 'center',
    },
    gridRow: { flexDirection: 'row' },
    dow: { width: `${100 / 7}%`, textAlign: 'center', fontSize: 11, fontWeight: '600', color: colors.textFaint },
    grid: { flexDirection: 'row', flexWrap: 'wrap', rowGap: 6 },
    cell: { width: `${100 / 7}%`, alignItems: 'center' },
    cellDot: { width: 38, height: 38, borderRadius: 19, alignItems: 'center', justifyContent: 'center' },
    cellToday: { borderWidth: 2, borderColor: colors.ink },
    cellNum: { fontSize: 13.5, fontWeight: '600' },
    legend: { flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 6, marginTop: 4 },
    legendText: { fontSize: 11, color: colors.textFaint },
    legendDot: { width: 12, height: 12, borderRadius: 4 },
    lifeMonth: { gap: 6 },
    lifeLabel: { fontSize: 12, fontWeight: '600', color: colors.textDim },
    lifeDots: { flexDirection: 'row', flexWrap: 'wrap', gap: 4 },
    lifeDot: { width: 14, height: 14, borderRadius: 4 },
    back: {
      flexDirection: 'row',
      alignSelf: 'center',
      alignItems: 'center',
      gap: 8,
      paddingHorizontal: space.lg,
      paddingVertical: space.md,
      borderRadius: radius.pill,
      backgroundColor: colors.surfaceAlt,
    },
    backText: { fontSize: 14, fontWeight: '600', color: colors.text },
  }),
);
