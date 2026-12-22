/**
 * Tasks: what you said you would do, and what others said they would.
 *
 * The list is grouped by what needs you first: late things, then things the
 * app could not settle on its own (whose promise, or which day), then the
 * rest. Every task keeps the words it came from one tap away.
 */

import { useState } from 'react';
import { RefreshControl, ScrollView, StyleSheet, View } from 'react-native';
import Animated, { FadeIn, LinearTransition } from 'react-native-reanimated';

import { useCompleteTask, useMarkImportant, useSetTaskOwner, useTasks } from '@/api/hooks';
import type { OwnerEvidence, TaskResponse } from '@/api/types';
import { useIsMe } from '@/store/useIsMe';
import {
  ActBadge,
  EmptyState,
  ErrorBanner,
  Loading,
  PageHeader,
  Quote,
  Screen,
  Segmented,
} from '@/ui/components';
import { Icon } from '@/ui/Icon';
import { Appear, Tap } from '@/ui/motion';
import { Text } from '@/ui/Text';
import { alpha, colors, formatDue, radius, space, type, themed } from '@/ui/theme';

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
  const open = filter === 'pending';
  const overdue = open ? data.filter((t) => t.is_overdue) : [];
  const unsure = open
    ? data.filter((t) => !t.is_overdue && (t.needs_clarification || t.owner_candidates.length > 0))
    : [];
  const rest = data.filter((t) => !overdue.includes(t) && !unsure.includes(t));
  const sections = [
    { key: 'overdue', title: 'Overdue', tone: colors.danger, items: overdue },
    { key: 'unsure', title: 'Needs a quick answer', tone: colors.warning, items: unsure },
    {
      key: 'rest',
      title: overdue.length + unsure.length > 0 ? 'Everything else' : '',
      tone: colors.textDim,
      items: rest,
    },
  ].filter((section) => section.items.length > 0);

  const summary = tasks.isLoading
    ? 'Loading…'
    : !open
      ? `${data.length} finished`
      : data.length === 0
        ? 'Nothing waiting on you'
        : [
            `${data.length} open`,
            overdue.length > 0 ? `${overdue.length} overdue` : '',
            unsure.length > 0 ? `${unsure.length} need an answer` : '',
          ]
            .filter(Boolean)
            .join(' · ');

  let position = 0;

  return (
    <Screen>
      <PageHeader title="Tasks" subtitle={summary} />
      <View style={styles.bar}>
        <Segmented
          value={filter}
          onChange={(value) => {
            setFilter(value);
            setExpanded(null);
          }}
          options={[
            { value: 'pending', label: 'Open' },
            { value: 'done', label: 'Done' },
          ]}
        />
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
          <View style={styles.column}>
            {tasks.isError ? (
              <ErrorBanner message={String(tasks.error)} onRetry={() => void tasks.refetch()} />
            ) : data.length === 0 ? (
              <EmptyState
                icon={open ? 'task_alt' : 'inventory_2'}
                tint={open ? colors.mint : undefined}
                title={open ? 'Nothing open' : 'Nothing finished yet'}
                detail={
                  open
                    ? 'Promises picked up from your conversations appear here. Ideas and suggestions never become tasks.'
                    : 'Tasks you tick off are kept here.'
                }
              />
            ) : null}

            {sections.map((section) => (
              <View key={section.key} style={{ gap: space.sm }}>
                {section.title ? (
                  <View style={styles.sectionHead}>
                    <View style={[styles.sectionDot, { backgroundColor: section.tone }]} />
                    <Text style={type.label}>{section.title}</Text>
                    <Text style={type.tiny}>{section.items.length}</Text>
                  </View>
                ) : null}
                {section.items.map((task) => (
                  <Appear key={task.id} index={position++}>
                    <TaskCard
                      task={task}
                      expanded={expanded === task.id}
                      onToggleExpand={() => setExpanded(expanded === task.id ? null : task.id)}
                      onComplete={() =>
                        complete.mutate({ id: task.id, done: task.status !== 'done' })
                      }
                      onToggleImportant={() =>
                        markImportant.mutate({ id: task.id, important: !task.important })
                      }
                      onSetOwner={(owner) => setOwner.mutate({ id: task.id, owner })}
                    />
                  </Appear>
                ))}
              </View>
            ))}
          </View>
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
  if (task.owner === 'self' || isMe(task.owner)) return 'You';
  if (task.owner === 'group') return 'Everyone';
  if (!task.owner || task.owner === 'unknown') return 'Owner unclear';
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
      return 'Assumed yours: no one else was speaking in that recording.';
    case 'stated_alone':
      return 'Yours: you said nobody else was there.';
    case 'voice':
      return 'Recognised by voice.';
    case 'unresolved_speaker':
      return 'Somebody said “I will”. The app cannot hear who.';
    default:
      return null;
  }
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
  // Amber for an attribution resting on inference rather than on something
  // the user told us, so a glance distinguishes them.
  const guessed = task.owner_evidence === 'sole_speaker';
  const unknown = !task.owner || task.owner === 'unknown';
  const due = task.due_date
    ? formatDue(task.due_date, task.needs_clarification ? null : task.due_time)
    : task.due_raw
      ? `“${task.due_raw}”`
      : null;
  const dueTone = task.is_overdue
    ? colors.danger
    : task.needs_clarification
      ? colors.warning
      : colors.textDim;
  const hasMore = task.source_quotes.length > 0 || !!note;

  return (
    <Animated.View
      layout={LinearTransition.duration(200)}
      style={[
        styles.card,
        task.is_overdue && !done && { borderColor: alpha(colors.danger, 0.45) },
        task.important && !done && { borderColor: alpha(colors.warning, 0.6) },
      ]}
    >
      <View style={styles.top}>
        <Tap
         
          accessibilityRole="checkbox"
          accessibilityState={{ checked: done }}
          accessibilityLabel={done ? `Mark “${task.title}” as not done` : `Mark “${task.title}” as done`}
          onPress={onComplete}
          style={styles.checkHit}
        >
          <View style={[styles.check, done && styles.checkDone]}>
            {done ? <Icon name="check" size={18} color={colors.onPastel} /> : null}
          </View>
        </Tap>

        <Tap
         
          accessibilityRole="button"
          accessibilityState={{ expanded }}
          accessibilityLabel={`${task.title}. ${expanded ? 'Hide' : 'Show'} where this came from`}
          disabled={!hasMore}
          onPress={onToggleExpand}
          style={styles.body}
        >
          <Text style={[styles.title, done && styles.struck]}>{task.title}</Text>

          <View style={styles.meta}>
            <View style={styles.metaItem}>
              <Icon name="event" size={15} color={dueTone} />
              <Text style={[styles.metaText, { color: dueTone }]}>
                {task.is_overdue && due
                  ? `Overdue · ${due}`
                  : task.needs_clarification && due
                    ? `${due}, to confirm`
                    : (due ?? 'No deadline')}
              </Text>
            </View>
            <View style={styles.metaItem}>
              <Icon
                name={unknown ? 'help' : 'person'}
                size={15}
                color={guessed ? colors.warning : colors.textDim}
              />
              <Text style={[styles.metaText, guessed && { color: colors.warning }]}>
                {ownerLabel(task, isMe)}
                {guessed ? ' (assumed)' : ''}
              </Text>
            </View>
          </View>

          <View style={styles.tags}>
            <ActBadge act={task.act} />
            {task.project ? <Text style={type.tiny}>{task.project}</Text> : null}
            <View style={{ flex: 1 }} />
            {hasMore ? (
              <Icon name={expanded ? 'expand_less' : 'expand_more'} size={20} color={colors.textFaint} />
            ) : null}
          </View>
        </Tap>

        <Tap
         
          accessibilityRole="button"
          accessibilityState={{ selected: !!task.important }}
          accessibilityLabel={task.important ? 'Unmark important' : 'Mark important'}
          onPress={onToggleImportant}
          style={[styles.star, task.important && { backgroundColor: colors.butter }]}
        >
          <Icon
            name="star"
            size={20}
            color={task.important ? colors.onPastel : colors.textFaint}
          />
        </Tap>
      </View>

      {/* An unresolved speaker is a question, not a dead end. One tap
          settles it with certain evidence, which is worth more than any
          inference the app could have made instead. */}
      {task.owner_candidates.length > 0 ? (
        <View style={styles.ask}>
          <Text style={styles.askText}>Who said it?</Text>
          <View style={styles.askRow}>
            {task.owner_candidates.map((name) => (
              <Tap
                key={name}
                accessibilityLabel={`It was ${name}`}
                onPress={() => onSetOwner(name === 'you' ? 'self' : name)}
                style={styles.askChip}
              >
                <Text style={styles.askChipText}>{name === 'you' ? 'Me' : name}</Text>
              </Tap>
            ))}
          </View>
        </View>
      ) : null}

      {expanded ? (
        <Animated.View entering={FadeIn.duration(220)} style={styles.more}>
          {task.source_quotes.length > 0 ? <Text style={type.label}>Where this came from</Text> : null}
          {task.source_quotes.map((quote, index) => (
            <Quote key={index} text={quote} />
          ))}
          {note ? (
            <Text style={[type.tiny, { marginTop: space.sm }, guessed && { color: colors.warning }]}>
              {note}
            </Text>
          ) : null}
        </Animated.View>
      ) : null}
    </Animated.View>
  );
}

const styles = themed(() =>
  StyleSheet.create({
    bar: { paddingHorizontal: space.lg, paddingBottom: space.sm },
    container: { paddingHorizontal: space.lg, paddingTop: space.sm, paddingBottom: space.xxl },
    column: { width: '100%', maxWidth: 720, alignSelf: 'center', gap: space.lg },
    sectionHead: {
      flexDirection: 'row',
      alignItems: 'center',
      gap: space.sm,
      paddingHorizontal: space.xs,
    },
    sectionDot: { width: 8, height: 8, borderRadius: 4 },

    card: {
      backgroundColor: colors.surface,
      borderRadius: radius.lg,
      borderWidth: 1,
      borderColor: 'transparent',
      paddingVertical: space.sm,
      paddingRight: space.sm,
    },
    top: { flexDirection: 'row', alignItems: 'flex-start' },
    checkHit: { width: 52, height: 48, alignItems: 'center', justifyContent: 'center' },
    check: {
      width: 26,
      height: 26,
      borderRadius: 13,
      borderWidth: 2,
      borderColor: colors.textFaint,
      alignItems: 'center',
      justifyContent: 'center',
    },
    checkDone: { backgroundColor: colors.mint, borderColor: colors.mint },
    body: { flex: 1, paddingVertical: space.sm + 2, gap: space.sm },
    title: { fontSize: 16, lineHeight: 22, fontWeight: '600', color: colors.text },
    struck: { textDecorationLine: 'line-through', color: colors.textDim },
    meta: { flexDirection: 'row', flexWrap: 'wrap', columnGap: space.lg, rowGap: space.xs },
    metaItem: { flexDirection: 'row', alignItems: 'center', gap: 6 },
    metaText: { fontSize: 13, lineHeight: 18, color: colors.textDim },
    tags: { flexDirection: 'row', alignItems: 'center', gap: space.sm },
    star: {
      width: 44,
      height: 44,
      borderRadius: 22,
      alignItems: 'center',
      justifyContent: 'center',
      marginTop: 2,
    },

    ask: {
      marginLeft: 52,
      marginRight: space.sm,
      marginBottom: space.sm,
      padding: space.md,
      gap: space.sm,
      borderRadius: radius.md,
      backgroundColor: alpha(colors.warning, 0.12),
    },
    askText: { fontSize: 13, fontWeight: '600', color: colors.text },
    askRow: { flexDirection: 'row', flexWrap: 'wrap', gap: space.sm },
    askChip: {
      minHeight: 40,
      justifyContent: 'center',
      paddingHorizontal: space.lg,
      borderRadius: radius.pill,
      backgroundColor: colors.surface,
      borderWidth: 1,
      borderColor: colors.border,
    },
    askChipText: { fontSize: 14, fontWeight: '600', color: colors.text },

    more: {
      marginLeft: 52,
      marginRight: space.sm,
      marginBottom: space.sm,
      paddingTop: space.md,
      borderTopWidth: 1,
      borderTopColor: colors.border,
    },
  }),
);
