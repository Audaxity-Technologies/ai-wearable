/**
 * What the records noticed, that nobody asked about.
 *
 * ## Why this sits above the ring and not in its own tab
 *
 * It is the one thing on the day screen the user might ACT on, and a
 * screen nobody opens is a feature nobody has. The ring answers "what
 * happened"; this answers "what now", and the second question is the one
 * people actually arrive with.
 *
 * ## The restraint is the design
 *
 * At most five, ranked against each other, with `considered` saying how
 * many there were. That is not a page size. This codebase already shipped
 * the alternative - an approval queue at roughly one card per minute of
 * speech, 43% rejected, 34 of 36 tasks cleared by hand - and the lesson
 * was that volume destroys the signal it is made of.
 *
 * So nothing here is dismissible, badged, or counted in red. A list of
 * five that is always worth reading needs no management; the moment it
 * needs management it has already failed.
 */

import { Icon, type IconName } from './Icon';
import { Pressable, StyleSheet, View } from 'react-native';
import { Text } from './Text';

import type { Noticing, NoticingKind } from '@/api/types';
import { Badge, Card, Quote, Row } from '@/ui/components';
import { colors, radius, space, type, themed } from '@/ui/theme';

/** One glyph per kind. Flat text, so no icon dependency is pulled in. */
const GLYPH: Record<NoticingKind, IconName> = {
  stale_commitment: 'history',
  due_soon: 'schedule',
  unanswered_ask: 'reply',
  drifting: 'update',
  going_quiet: 'person_off',
};

/**
 * Colour by urgency, not by kind.
 *
 * The user is scanning for "does anything need me today", and grouping by
 * category would make them do that sorting themselves.
 */
function tone(item: Noticing): string {
  if (item.kind === 'due_soon') return colors.accent;
  if (item.kind === 'going_quiet') return colors.textFaint;
  if (item.score >= 100) return colors.danger;
  return colors.warning;
}

export function NoticingsCard({
  noticings,
  considered,
  onOpenTask,
  onOpenPerson,
}: {
  noticings: Noticing[];
  considered: number;
  onOpenTask: (taskId: string) => void;
  onOpenPerson: (personId: string) => void;
}) {
  // Nothing to say is said by saying nothing. An empty-state card here
  // would be a permanent fixture reporting its own emptiness.
  if (noticings.length === 0) return null;

  const hidden = Math.max(0, considered - noticings.length);

  return (
    <Card>
      <Row style={{ justifyContent: 'space-between' }}>
        <Text style={type.heading}>Worth knowing</Text>
        {hidden > 0 ? (
          <Badge label={`+${hidden} more`} color={colors.textFaint} />
        ) : null}
      </Row>

      <View style={{ marginTop: space.sm, gap: space.sm }}>
        {noticings.map((item) => (
          <Pressable
            key={`${item.kind}-${item.task_id ?? item.person_id ?? item.title}`}
            onPress={() => {
              if (item.task_id) onOpenTask(item.task_id);
              else if (item.person_id) onOpenPerson(item.person_id);
            }}
            style={styles.row}
          >
            <Row style={{ alignItems: 'flex-start', gap: space.sm }}>
              <View style={styles.glyph}>
                <Icon name={GLYPH[item.kind]} size={18} color={tone(item)} />
              </View>
              <View style={{ flex: 1 }}>
                <Text style={type.body}>{item.title}</Text>
                <Text style={[type.dim, { marginTop: 2 }]}>{item.detail}</Text>

                {/* The words that justify saying it. The claim and the
                    evidence travel together, here as everywhere. */}
                {item.quotes.length > 0 ? (
                  <View style={{ marginTop: space.xs }}>
                    <Quote text={item.quotes[0]} />
                  </View>
                ) : null}

                {item.suggestion ? (
                  <Text
                    style={[
                      type.tiny,
                      { marginTop: space.xs, color: colors.accent },
                    ]}
                  >
                    {item.suggestion}
                  </Text>
                ) : null}
              </View>
            </Row>
          </Pressable>
        ))}
      </View>

      {hidden > 0 ? (
        <Text style={[type.tiny, { marginTop: space.sm }]}>
          {hidden} more did not make the cut. This list is ranked, not
          filtered — a longer one would just be a list you close.
        </Text>
      ) : null}
    </Card>
  );
}

const styles = themed(() => StyleSheet.create({
  row: {
    borderLeftWidth: 2,
    borderLeftColor: colors.border,
    paddingLeft: space.sm,
    paddingVertical: space.xs,
    borderRadius: radius.sm,
  },
  glyph: { width: 22, height: 22, alignItems: 'center', justifyContent: 'center' },
}));
