/**
 * Where the week actually went.
 *
 * ## Reports, never grades
 *
 * There is no score here, no streak, no "you were 20% more productive".
 * A memory product that editorialises about your life is one you stop
 * opening, and it would also be lying: the app sees the fraction of your
 * week that reached a microphone, which on this hardware is small.
 *
 * So the caveat is printed FIRST, above every number it qualifies. Three
 * days of audio out of seven does not become "your week" just because it
 * is all we have, and a summary that opens with its own limits is one the
 * reader can calibrate against.
 *
 * ## Built from the same arcs the ring draws
 *
 * Not recomputed. A review that could disagree with the day screen it
 * came from would be worse than no review, because both would then need
 * checking.
 */

import { ScrollView, StyleSheet, View } from 'react-native';
import { Text } from '@/ui/Text';

import { useWeeklyReview } from '@/api/hooks';
import type { DayLine } from '@/api/types';
import {
  Badge,
  Card,
  EmptyState,
  ErrorBanner,
  Loading,
  Row,
  Screen,
} from '@/ui/components';
import { colors, radius, space, type, themed } from '@/ui/theme';

function spanLabel(seconds: number): string {
  const total = Math.round(seconds);
  if (total < 60) return `${total}s`;
  const hours = Math.floor(total / 3600);
  const minutes = Math.round((total % 3600) / 60);
  if (hours === 0) return `${minutes}m`;
  return minutes === 0 ? `${hours}h` : `${hours}h ${minutes}m`;
}

/** YYYY-MM-DD as a LOCAL date; `new Date(iso)` would parse it as UTC. */
function localDate(iso: string): Date {
  const [year, month, day] = iso.split('-').map(Number);
  return new Date(year, (month ?? 1) - 1, day ?? 1);
}

export default function ReviewScreen() {
  const review = useWeeklyReview();
  const data = review.data;

  const peak = Math.max(1, ...(data?.days ?? []).map((d) => d.recorded_s));

  return (
    <Screen>
      <ScrollView contentContainerStyle={styles.container}>
        {review.isLoading ? <Loading label="Reading your week…" /> : null}
        {review.isError ? (
          <ErrorBanner
            message={
              review.error instanceof Error
                ? review.error.message
                : 'Could not load'
            }
          />
        ) : null}

        {data ? (
          <>
            {/* First, above everything it qualifies. */}
            {data.caveat ? (
              <Card style={{ borderColor: colors.warning }}>
                <Text style={[type.body, { color: colors.warning }]}>
                  {data.caveat}
                </Text>
              </Card>
            ) : null}

            <Card>
              <Text style={type.heading}>
                {localDate(data.start).toLocaleDateString('en-IN', {
                  day: 'numeric',
                  month: 'short',
                })}
                {' – '}
                {localDate(data.end).toLocaleDateString('en-IN', {
                  day: 'numeric',
                  month: 'short',
                })}
              </Text>

              <Row style={{ marginTop: space.md, gap: space.lg }}>
                <Figure value={spanLabel(data.recorded_s)} label="recorded" />
                <Figure value={spanLabel(data.talk_s)} label="talking" />
                <Figure
                  value={String(data.conversations)}
                  label={data.conversations === 1 ? 'conversation' : 'conversations'}
                />
              </Row>

              {/* Seven bars. The gaps are as much of the picture as the
                  bars, which is why empty days are drawn rather than
                  skipped. */}
              <Row style={styles.bars}>
                {data.days.map((line) => (
                  <Bar key={line.date} line={line} peak={peak} />
                ))}
              </Row>

              <Text style={[type.tiny, { marginTop: space.sm }]}>
                {data.days_with_anything} of 7 days have any audio
                {data.busiest_day
                  ? ` · busiest was ${localDate(
                      data.busiest_day,
                    ).toLocaleDateString('en-IN', { weekday: 'long' })}`
                  : ''}
              </Text>
            </Card>

            <Card>
              <Text style={type.heading}>What you took on</Text>
              <Row style={{ marginTop: space.md, gap: space.lg }}>
                <Figure value={String(data.made)} label="picked up" />
                <Figure value={String(data.completed)} label="closed" />
                <Figure value={String(data.still_open)} label="still open" />
              </Row>
              {data.overdue > 0 ? (
                <Text
                  style={[
                    type.dim,
                    { marginTop: space.sm, color: colors.warning },
                  ]}
                >
                  {data.overdue} of those have a date that has passed.
                </Text>
              ) : null}
              {data.made === 0 ? (
                <Text style={[type.dim, { marginTop: space.sm }]}>
                  Nothing was picked up this week. That can mean a quiet
                  week or a week the app did not hear.
                </Text>
              ) : null}
            </Card>

            {data.people.length > 0 || data.places.length > 0 ? (
              <Card>
                <Text style={type.heading}>Who and where</Text>
                {data.people.length > 0 ? (
                  <Row
                    style={{
                      gap: space.xs,
                      flexWrap: 'wrap',
                      marginTop: space.sm,
                    }}
                  >
                    {data.people.map((name) => (
                      <Badge key={name} label={name} color={colors.accent} />
                    ))}
                  </Row>
                ) : null}
                {data.places.length > 0 ? (
                  <Row
                    style={{
                      gap: space.xs,
                      flexWrap: 'wrap',
                      marginTop: space.sm,
                    }}
                  >
                    {data.places.map((place) => (
                      <Badge
                        key={place}
                        label={place}
                        color={colors.textFaint}
                      />
                    ))}
                  </Row>
                ) : null}
                <Text style={[type.tiny, { marginTop: space.sm }]}>
                  Only people you labelled on a conversation appear here.
                </Text>
              </Card>
            ) : null}

            {data.days_with_anything === 0 ? (
              <EmptyState
                icon="calendar_month"
                tint={colors.mint}
                title="Nothing to review"
                detail="No audio reached the server this week, so there is nothing here that would be true."
              />
            ) : null}
          </>
        ) : null}
      </ScrollView>
    </Screen>
  );
}

function Figure({ value, label }: { value: string; label: string }) {
  return (
    <View>
      <Text style={styles.figure}>{value}</Text>
      <Text style={type.tiny}>{label}</Text>
    </View>
  );
}

function Bar({ line, peak }: { line: DayLine; peak: number }) {
  const height = Math.max(3, Math.round((line.recorded_s / peak) * 56));
  const day = localDate(line.date);
  return (
    <View style={{ alignItems: 'center', flex: 1, gap: 4 }}>
      <View style={styles.barTrack}>
        <View
          style={[
            styles.bar,
            {
              height,
              backgroundColor:
                line.recorded_s > 0 ? colors.accent : colors.surfaceAlt,
            },
          ]}
        />
      </View>
      <Text style={type.tiny}>
        {day.toLocaleDateString('en-IN', { weekday: 'narrow' })}
      </Text>
    </View>
  );
}

const styles = themed(() => StyleSheet.create({
  container: { padding: space.lg, gap: space.md, paddingBottom: space.xxl },
  figure: {
    fontSize: 24,
    fontWeight: '300',
    color: colors.text,
    fontVariant: ['tabular-nums'],
  },
  bars: { marginTop: space.lg, alignItems: 'flex-end', gap: space.xs },
  barTrack: { height: 56, justifyContent: 'flex-end' },
  bar: { width: 18, borderRadius: radius.sm },
}));
