/**
 * What happened on a day.
 *
 * ## The question this answers, which nothing else did
 *
 * The ring shows when you were recording and roughly where. The week
 * review shows totals. Neither answers "what happened yesterday", which is
 * the thing people actually want from a day they half remember.
 *
 * ## Three kinds, kept apart
 *
 * A commitment you made, a decision that was settled, and something you
 * asked of somebody else are different obligations, and flattening them
 * into one list of "items" is how an assistant starts telling you that you
 * agreed to things. Suggestions appear nowhere: "maybe we should" is not
 * something that happened.
 *
 * ## Every line carries its quote
 *
 * This is the screen most likely to be skimmed and trusted, so it is the
 * one where an unsupported claim does the most damage. The words that
 * produced each line are shown underneath it, not hidden behind a tap.
 *
 * ## It does not summarise further
 *
 * The titles are the extractor's own words, already checked against the
 * transcript. Writing a smoother sentence over them would mean putting
 * language in your mouth that no recording contains.
 */

import { useState } from 'react';
import { ScrollView, StyleSheet, View } from 'react-native';
import { Text } from '@/ui/Text';

import { useDayRecap } from '@/api/hooks';
import type { RecapMoment } from '@/api/types';
import {
  Card,
  EmptyState,
  ErrorBanner,
  Loading,
  Row,
  Screen,
} from '@/ui/components';
import { Icon } from '@/ui/Icon';
import { Tap } from '@/ui/motion';
import { colors, space, type, themed } from '@/ui/theme';

/** YYYY-MM-DD as a LOCAL date; `new Date(iso)` would parse it as UTC. */
function localDate(iso: string): Date {
  const [year, month, day] = iso.split('-').map(Number);
  return new Date(year, (month ?? 1) - 1, day ?? 1);
}

function isoDay(date: Date): string {
  return [
    date.getFullYear(),
    String(date.getMonth() + 1).padStart(2, '0'),
    String(date.getDate()).padStart(2, '0'),
  ].join('-');
}

function Moment({ moment }: { moment: RecapMoment }) {
  return (
    <View style={styles.moment}>
      <Text style={type.body}>{moment.title}</Text>
      {moment.due ? (
        <Text style={[type.tiny, { color: colors.accent }]}>
          due {localDate(moment.due).toLocaleDateString('en-IN', {
            day: 'numeric',
            month: 'short',
          })}
        </Text>
      ) : null}
      {moment.quote ? (
        // Verbatim. The whole screen rests on being checkable.
        <Text style={styles.quote}>“{moment.quote}”</Text>
      ) : null}
    </View>
  );
}

function Section({
  title,
  note,
  moments,
}: {
  title: string;
  note: string;
  moments: RecapMoment[];
}) {
  if (moments.length === 0) return null;
  return (
    <Card>
      <Text style={type.heading}>{title}</Text>
      <Text style={[type.tiny, { marginBottom: space.sm }]}>{note}</Text>
      {moments.map((moment, index) => (
        <Moment key={`${moment.session_id}-${index}`} moment={moment} />
      ))}
    </Card>
  );
}

export default function RecapScreen() {
  const [offset, setOffset] = useState(0);
  const target = new Date();
  target.setDate(target.getDate() - offset);
  const date = offset === 0 ? null : isoDay(target);

  const recap = useDayRecap(date);
  const data = recap.data;

  const nothing =
    data &&
    data.commitments.length === 0 &&
    !data.promised?.length &&
    data.decisions.length === 0 &&
    data.asks.length === 0 &&
    data.still_open.length === 0;

  return (
    <Screen>
      <ScrollView contentContainerStyle={styles.container}>
        <Row style={styles.nav}>
          <Tap
            accessibilityLabel="Earlier day"
            onPress={() => setOffset(offset + 1)}
            style={styles.step}
          >
            <Icon name="chevron_left" size={22} color={colors.text} />
          </Tap>
          <Text style={type.heading}>
            {offset === 0
              ? 'Today'
              : offset === 1
                ? 'Yesterday'
                : target.toLocaleDateString('en-IN', {
                    weekday: 'long',
                    day: 'numeric',
                    month: 'short',
                  })}
          </Text>
          <Tap
            accessibilityLabel="Later day"
            disabled={offset === 0}
            onPress={() => setOffset(offset - 1)}
            style={[styles.step, offset === 0 && { opacity: 0.35 }]}
          >
            <Icon name="chevron_right" size={22} color={colors.text} />
          </Tap>
        </Row>

        {recap.isLoading ? <Loading label="Reading the day…" /> : null}
        {recap.isError ? (
          <ErrorBanner
            message={
              recap.error instanceof Error
                ? recap.error.message
                : 'Could not load'
            }
          />
        ) : null}

        {data ? (
          <>
            {data.conversations > 0 ? (
              <Card>
                <Text style={type.body}>
                  {data.conversations}{' '}
                  {data.conversations === 1 ? 'conversation' : 'conversations'}
                  {data.people.length > 0
                    ? ` · with ${data.people.join(', ')}`
                    : ''}
                </Text>
                {data.places.length > 0 ? (
                  <Text style={[type.tiny, { marginTop: space.xs }]}>
                    {data.places.join(' · ')}
                  </Text>
                ) : null}
              </Card>
            ) : null}

            <Section
              title="You said you would"
              note="Commitments you made yourself."
              moments={data.commitments}
            />
            <Section
              title="Others said they would"
              note="Worth a nudge if they go quiet."
              moments={data.promised ?? []}
            />
            <Section
              title="Settled"
              note="Decisions, as opposed to things floated."
              moments={data.decisions}
            />
            <Section
              title="You asked for"
              note="Taken on by somebody else."
              moments={data.asks}
            />

            {data.still_open.length > 0 ? (
              <Card>
                <Text style={type.heading}>Still open from this day</Text>
                {data.still_open.map((title) => (
                  <Text key={title} style={[type.body, styles.openItem]}>
                    {title}
                  </Text>
                ))}
              </Card>
            ) : null}

            {nothing ? (
              <EmptyState
                icon="event_busy"
                title={
                  data.conversations === 0
                    ? 'Nothing was recorded'
                    : 'Nothing was picked up'
                }
                // Both readings are stated, because the app cannot tell
                // them apart and pretending otherwise would be a guess
                // about the user's day.
                detail={
                  data.conversations === 0
                    ? 'No audio for this day. That can mean a quiet day or a day the app did not hear.'
                    : 'There was audio, but nothing in it was a commitment, a decision or an ask.'
                }
              />
            ) : null}
          </>
        ) : null}
      </ScrollView>
    </Screen>
  );
}

const styles = themed(() => StyleSheet.create({
  container: { padding: space.md, gap: space.md, paddingBottom: space.xl },
  nav: { justifyContent: 'space-between', alignItems: 'center' },
  step: {
    width: 44,
    height: 44,
    borderRadius: 22,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: colors.surface,
  },
  moment: {
    marginTop: space.sm,
    paddingLeft: space.sm,
    borderLeftWidth: 2,
    borderLeftColor: colors.accentSoft,
  },
  quote: {
    ...type.tiny,
    color: colors.textDim,
    fontStyle: 'italic',
    marginTop: space.xs,
  },
  openItem: { marginTop: space.xs },
}));
