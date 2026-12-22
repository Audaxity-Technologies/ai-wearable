import { useState } from 'react';
import {
  Pressable,
  RefreshControl,
  ScrollView,
  StyleSheet,
  View,
} from 'react-native';
import { Text } from '@/ui/Text';

import { useCompleteTask, useMarkImportant, useSetTaskOwner, useTasks } from '@/api/hooks';
import type { OwnerEvidence, TaskResponse } from '@/api/types';
import {
  ActBadge,
  Badge,
  Card,
  EmptyState,
  ErrorBanner,
  Loading,
  Quote,
  Row,
  Screen,
} from '@/ui/components';
import { useIsMe } from '@/store/useIsMe';
import { colors, formatDue, radius, space, type, themed } from '@/ui/theme';

type Filter = 'pending' | 'done';

export default function TasksScreen() {
  const [filter, setFilter] = useState<Filter>('pending');
  const tasks = useTasks(filter);
  const complete = useCompleteTask();
  const setOwner = useSetTaskOwner();
  const markImportant = useMarkImportant();
  const [expanded, setExpanded] = useState<string | null>(null);

  // Important first; otherwise the server's order stands (sort is stable).
  const data = [...(tasks.data ?? [])].sort(
    (a, b) => Number(!!b.important) - Number(!!a.important),
  );
  const overdue = data.filter((t) => t.is_overdue);
  const unclear = data.filter((t) => t.needs_clarification);

  return (
    <Screen>
      <View style={styles.filters}>
        {(['pending', 'done'] as Filter[]).map((value) => (
          <Pressable
            key={value}
            onPress={() => setFilter(value)}
            style={[styles.filter, filter === value && styles.filterActive]}
          >
            <Text
              style={[
                type.dim,
                filter === value && { color: colors.text, fontWeight: '600' },
              ]}
            >
              {value === 'pending' ? 'Open' : 'Done'}
            </Text>
          </Pressable>
        ))}
      </View>

      {tasks.isLoading ? (
        <Loading />
      ) : (
        <ScrollView
          contentContainerStyle={styles.container}
          refreshControl={
            <RefreshControl
              refreshing={tasks.isFetching}
              onRefresh={() => void tasks.refetch()}
              tintColor={colors.textDim}
            />
          }
        >
          {tasks.isError ? <ErrorBanner message={String(tasks.error)} /> : null}

          {filter === 'pending' && (overdue.length > 0 || unclear.length > 0) ? (
            <Text style={[type.dim, { marginBottom: space.sm }]}>
              {overdue.length > 0 ? `${overdue.length} overdue` : ''}
              {overdue.length > 0 && unclear.length > 0 ? ' · ' : ''}
              {unclear.length > 0
                ? `${unclear.length} with an unclear deadline`
                : ''}
            </Text>
          ) : null}

          {data.length === 0 ? (
            <EmptyState
              title={filter === 'pending' ? 'Nothing open' : 'Nothing completed'}
              detail={
                filter === 'pending'
                  ? 'Commitments picked up from your conversations appear here. Suggestions never become tasks.'
                  : undefined
              }
            />
          ) : (
            data.map((task) => (
              <TaskCard
                key={task.id}
                task={task}
                expanded={expanded === task.id}
                onToggleExpand={() =>
                  setExpanded(expanded === task.id ? null : task.id)
                }
                onComplete={() =>
                  complete.mutate({
                    id: task.id,
                    done: task.status !== 'done',
                  })
                }
                onToggleImportant={() =>
                  markImportant.mutate({ id: task.id, important: !task.important })
                }
                onSetOwner={(owner) =>
                  setOwner.mutate({ id: task.id, owner })
                }
              />
            ))
          )}
        </ScrollView>
      )}
    </Screen>
  );
}

/**
 * How an owner reads, and how sure we are.
 *
 * `self` is the account holder. It stays the literal string "self" all the
 * way from extraction so that nothing has to know the user's name, and is
 * rendered here - the one place that should decide what it looks like.
 */
function ownerLabel(task: TaskResponse, isMe: (name: string) => boolean): string {
  if (task.owner === 'self' || isMe(task.owner)) return 'you';
  if (task.owner === 'group') return 'everyone';
  if (!task.owner || task.owner === 'unknown') return 'owner unclear';
  return task.owner;
}

/**
 * The sentence under an attribution.
 *
 * Only shown where it changes how much the user should trust it. "Pulkit
 * said so" needs no footnote; "we think this was you because yours was the
 * only voice" very much does.
 */
function evidenceNote(evidence: OwnerEvidence): string | null {
  switch (evidence) {
    case 'sole_speaker':
      return 'Assumed yours — no one else was speaking in that recording.';
    case 'stated_alone':
      return 'Yours — you said nobody else was there.';
    case 'voice':
      return 'Recognised by voice.';
    case 'unresolved_speaker':
      return 'Somebody said “I will”. The app cannot hear who.';
    default:
      return null;
  }
}

function ownerColour(evidence: OwnerEvidence): string {
  // Amber for an attribution resting on inference rather than on
  // something the user told us, so a glance distinguishes them.
  if (evidence === 'sole_speaker') return colors.warning;
  if (evidence === 'unresolved_speaker') return colors.textFaint;
  return colors.accent;
}

function TaskCard({
  task,
  expanded,
  onToggleExpand,
  onComplete,
  onToggleImportant,
  onSetOwner,
}: {
  task: TaskResponse;
  expanded: boolean;
  onToggleExpand: () => void;
  onComplete: () => void;
  onToggleImportant: () => void;
  onSetOwner: (owner: string) => void;
}) {
  const done = task.status === 'done';
  const note = evidenceNote(task.owner_evidence);
  const isMe = useIsMe();
  return (
    <Card>
      <Row style={{ alignItems: 'flex-start' }}>
        <Pressable
          accessibilityRole="checkbox"
          accessibilityState={{ checked: done }}
          accessibilityLabel={done ? 'Mark as not done' : 'Mark as done'}
          onPress={onComplete}
          style={[styles.checkbox, done && styles.checkboxDone]}
        >
          {done ? <Text style={styles.check}>✓</Text> : null}
        </Pressable>

        <Pressable style={{ flex: 1 }} onPress={onToggleExpand}>
          <Text
            style={[
              type.body,
              { fontWeight: '600' },
              done && styles.struck,
            ]}
          >
            {task.title}
          </Text>

          <Row style={{ marginTop: space.sm, flexWrap: 'wrap' }}>
            <ActBadge act={task.act} />
            <Badge
              label={ownerLabel(task, isMe)}
              color={ownerColour(task.owner_evidence)}
            />
            {task.is_overdue ? (
              <Badge label="overdue" color={colors.danger} />
            ) : null}
            {task.needs_clarification ? (
              <Badge label="date unclear" color={colors.warning} />
            ) : null}
          </Row>

          <Text style={[type.dim, { marginTop: space.sm }]}>
            {task.due_date
              ? `Due ${formatDue(task.due_date, task.needs_clarification ? null : task.due_time)}`
              : task.due_raw
                ? `Due “${task.due_raw}” — needs confirming`
                : 'No deadline'}
            {task.project ? ` · ${task.project}` : ''}
          </Text>

          {note ? (
            <Text
              style={[
                type.tiny,
                {
                  marginTop: space.xs,
                  color:
                    task.owner_evidence === 'sole_speaker'
                      ? colors.warning
                      : colors.textFaint,
                },
              ]}
            >
              {note}
            </Text>
          ) : null}

          {/* An unresolved speaker is a question, not a dead end. One tap
              settles it with certain evidence, which is worth more than
              any inference the app could have made instead. */}
          {task.owner_candidates.length > 0 ? (
            <Row style={{ gap: space.xs, flexWrap: 'wrap', marginTop: space.sm }}>
              <Text style={type.tiny}>Who said it?</Text>
              {task.owner_candidates.map((name) => (
                <Pressable
                  key={name}
                  onPress={() =>
                    onSetOwner(name === 'you' ? 'self' : name)
                  }
                >
                  <Badge label={name} color={colors.accent} />
                </Pressable>
              ))}
            </Row>
          ) : null}

          {expanded ? (
            <View style={{ marginTop: space.sm }}>
              {task.source_quotes.map((quote, index) => (
                <Quote key={index} text={quote} />
              ))}
            </View>
          ) : task.source_quotes.length > 0 ? (
            <Text style={[type.tiny, { marginTop: space.sm }]}>
              Tap to see where this came from
            </Text>
          ) : null}
        </Pressable>
        <Pressable
          accessibilityRole="button"
          accessibilityState={{ selected: !!task.important }}
          accessibilityLabel={task.important ? 'Unmark important' : 'Mark important'}
          onPress={onToggleImportant}
          hitSlop={10}
          style={{ paddingLeft: space.sm }}
        >
          <Text style={{ fontSize: 20, color: task.important ? colors.warning : colors.textFaint }}>
            {task.important ? '★' : '☆'}
          </Text>
        </Pressable>
      </Row>
    </Card>
  );
}

const styles = themed(() => StyleSheet.create({
  container: { padding: space.lg, paddingBottom: space.xxl },
  filters: {
    flexDirection: 'row',
    gap: space.sm,
    paddingHorizontal: space.lg,
    paddingTop: space.md,
  },
  filter: {
    paddingVertical: space.sm,
    paddingHorizontal: space.lg,
    borderRadius: radius.pill,
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.border,
  },
  filterActive: { backgroundColor: colors.surfaceAlt, borderColor: colors.accent },
  checkbox: {
    width: 24,
    height: 24,
    borderRadius: 6,
    borderWidth: 2,
    borderColor: colors.border,
    alignItems: 'center',
    justifyContent: 'center',
    marginTop: 2,
  },
  checkboxDone: { backgroundColor: colors.mint, borderColor: colors.mint },
  check: { color: colors.onPastel, fontSize: 14, fontWeight: '800' },
  struck: { textDecorationLine: 'line-through', color: colors.textDim },
}));
