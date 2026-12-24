/**
 * Tasks: what you said you would do, and what others said they would.
 *
 * The list is grouped by what needs you first: late things, then things the
 * app could not settle on its own (whose promise, or which day), then the
 * rest. Every task keeps the words it came from one tap away.
 */

import { useRouter } from 'expo-router';
import { useState } from 'react';
import { RefreshControl, ScrollView, StyleSheet, View } from 'react-native';

import { useTasks } from '@/api/hooks';
import type { TaskResponse } from '@/api/types';
import {
  EmptyState,
  ErrorBanner,
  Loading,
  PageHeader,
  Screen,
  Segmented,
} from '@/ui/components';
import { Appear } from '@/ui/motion';
import { TaskCard } from '@/ui/TaskCard';
import { Text } from '@/ui/Text';
import { colors, space, type, themed } from '@/ui/theme';

type Filter = 'mine' | 'others' | 'done';

/** Said by the server; an older one says nothing, and all were yours. */
const sideOf = (task: TaskResponse) => task.side ?? 'mine';

const nameOf = (task: TaskResponse) =>
  !task.owner || task.owner === 'unknown' ? 'Someone else' : task.owner;

export default function TasksScreen() {
  const router = useRouter();
  const [filter, setFilter] = useState<Filter>('mine');
  const done = filter === 'done';
  const tasks = useTasks(done ? 'done' : 'pending');
  const [expanded, setExpanded] = useState<string | null>(null);

  // Important first; otherwise the server's order stands (sort is stable).
  const all = [...(tasks.data ?? [])].sort(
    (a, b) => Number(!!b.important) - Number(!!a.important),
  );
  const theirs = done ? [] : all.filter((t) => sideOf(t) === 'theirs');
  const others = filter === 'others';
  const data = done ? all : others ? theirs : all.filter((t) => sideOf(t) !== 'theirs');
  const open = filter === 'mine';
  // First, because until it is answered it is nobody's.
  const whose = open ? data.filter((t) => sideOf(t) === 'unattributed') : [];
  const overdue = open ? data.filter((t) => !whose.includes(t) && t.is_overdue) : [];
  const unsure = open
    ? data.filter((t) => !whose.includes(t) && !t.is_overdue && t.needs_clarification)
    : [];
  const rest = data.filter((t) => ![...whose, ...overdue, ...unsure].includes(t));
  const people = [...new Set(theirs.map(nameOf))].sort((a, b) => a.localeCompare(b));
  const sections = others
    ? people.map((name) => ({
        key: name,
        title: name,
        tone: colors.pink,
        items: theirs.filter((t) => nameOf(t) === name),
      }))
    : [
    { key: 'whose', title: 'Is this yours?', tone: colors.warning, items: whose },
    { key: 'overdue', title: 'Overdue', tone: colors.danger, items: overdue },
    { key: 'unsure', title: 'Needs a quick answer', tone: colors.warning, items: unsure },
    {
      key: 'rest',
      title: whose.length + overdue.length + unsure.length > 0 ? 'Everything else' : '',
      tone: colors.textDim,
      items: rest,
    },
  ].filter((section) => section.items.length > 0);

  const summary = tasks.isLoading
    ? 'Loading…'
    : done
      ? `${data.length} finished`
      : others
        ? data.length === 0
          ? 'Nobody owes you anything'
          : `${data.length} thing${data.length === 1 ? '' : 's'} other people said they would do`
      : data.length === 0
        ? 'Nothing waiting on you'
        : [
            data.length > whose.length ? `${data.length - whose.length} open` : '',
            overdue.length > 0 ? `${overdue.length} overdue` : '',
            whose.length + unsure.length > 0 ? `${whose.length + unsure.length} to answer` : '',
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
            { value: 'mine', label: 'Mine' },
            { value: 'others', label: 'Others', count: theirs.length },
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
                icon={open ? 'task_alt' : others ? 'group' : 'inventory_2'}
                tint={open ? colors.mint : others ? colors.pink : undefined}
                title={open ? 'Nothing open' : others ? 'Nothing from others' : 'Nothing finished yet'}
                detail={
                  others
                    ? 'When someone tells you they will do something, it is kept here under their name. It never becomes your task.'
                    : open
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
                      onOpen={
                        task.source_session_ids.length > 0
                          ? () =>
                              router.push(
                                `/conversation/${task.source_session_ids[task.source_session_ids.length - 1]}`,
                              )
                          : undefined
                      }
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
  }),
);
