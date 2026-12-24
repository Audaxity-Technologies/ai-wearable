/**
 * Everything open with one person, before you see them.
 *
 * ## Why this one has no cap and no ranking
 *
 * Every other surface in this app withholds. The noticings list is capped
 * at five because a queue nobody can finish is a queue nobody reads, and
 * that lesson was learned the expensive way — 59 approvals an hour, 43%
 * rejected.
 *
 * This is the opposite case. It is PULLED: the user asked for it, in the
 * one minute before walking into a conversation, which is the single
 * moment it cannot be noise. Withholding here would just be unhelpful.
 *
 * ## The two columns are not symmetrical
 *
 * What they owe you is resolved by name — a task records its owner.
 * What YOU owe them cannot be, because a task records who will do a thing
 * and never who it was promised to. The link is the conversation: a
 * commitment made while this person was in the room is a commitment to
 * them. That is weaker, and the heading says so rather than implying the
 * app knows who you promised.
 */

import { useLocalSearchParams } from 'expo-router';
import { ScrollView, StyleSheet, View } from 'react-native';
import { Text } from '@/ui/Text';

import { usePrepBrief } from '@/api/hooks';
import type { Noticing } from '@/api/types';
import {
  Badge,
  Card,
  EmptyState,
  ErrorBanner,
  Loading,
  Quote,
  Row,
  Screen,
} from '@/ui/components';
import { colors, formatDate, space, type, themed } from '@/ui/theme';

export default function BriefScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const brief = usePrepBrief(id ?? null);
  const data = brief.data;

  const nothingOpen =
    data &&
    data.they_owe.length === 0 &&
    data.you_owe.length === 0 &&
    data.together.length === 0;

  return (
    <Screen>
      <ScrollView contentContainerStyle={styles.container}>
        {brief.isLoading ? <Loading label="Reading what is open…" /> : null}
        {brief.isError ? (
          <ErrorBanner
            message={
              brief.error instanceof Error
                ? brief.error.message
                : 'Could not load'
            }
          />
        ) : null}

        {data ? (
          <>
            <Card>
              <Text style={type.title}>{data.name}</Text>
              <Text style={[type.dim, { marginTop: space.xs }]}>
                {data.conversations} conversation
                {data.conversations === 1 ? '' : 's'}
                {data.last_seen
                  ? ` · last on ${formatDate(data.last_seen)}`
                  : ''}
              </Text>
            </Card>

            {nothingOpen ? (
              <EmptyState
                icon="handshake"
                tint={colors.mint}
                title="Nothing open with them"
                detail="No commitment either way is still outstanding. That is a statement about what was recorded, not about what was agreed."
              />
            ) : null}

            <Section
              title={`${data.name} owes you`}
              items={data.they_owe}
              tint={colors.warning}
            />
            <Section
              title={`You owe ${data.name}`}
              items={data.you_owe}
              tint={colors.accent}
              footnote="Commitments you made in conversations they were in. A task records who will do it, never who it was promised to, so this is the conversation they came out of rather than a named promise."
            />
            <Section
              title="Agreed together"
              items={data.together}
              tint={colors.textDim}
            />

            {data.recent.length > 0 ? (
              <Card>
                <Text style={type.heading}>Last things said</Text>
                <View style={{ marginTop: space.sm, gap: space.sm }}>
                  {data.recent.map((line, index) => (
                    <Quote key={index} text={line} />
                  ))}
                </View>
                <Text style={[type.tiny, { marginTop: space.sm }]}>
                  From conversations they were labelled in — not necessarily
                  said by them.
                </Text>
              </Card>
            ) : null}
          </>
        ) : null}
      </ScrollView>
    </Screen>
  );
}

function Section({
  title,
  items,
  tint,
  footnote,
}: {
  title: string;
  items: Noticing[];
  tint: string;
  footnote?: string;
}) {
  if (items.length === 0) return null;
  return (
    <Card>
      <Row style={{ justifyContent: 'space-between' }}>
        <Text style={type.heading}>{title}</Text>
        <Badge label={String(items.length)} color={tint} />
      </Row>
      <View style={{ marginTop: space.sm, gap: space.md }}>
        {items.map((item) => (
          <View key={item.task_id ?? item.title}>
            <Text style={type.body}>{item.title}</Text>
            <Text style={[type.tiny, { marginTop: 2 }]}>{item.detail}</Text>
            {item.quotes.length > 0 ? (
              <View style={{ marginTop: space.xs }}>
                <Quote text={item.quotes[0]} />
              </View>
            ) : null}
          </View>
        ))}
      </View>
      {footnote ? (
        <Text style={[type.tiny, { marginTop: space.sm }]}>{footnote}</Text>
      ) : null}
    </Card>
  );
}

const styles = themed(() => StyleSheet.create({
  container: { padding: space.lg, gap: space.md, paddingBottom: space.xxl },
}));
