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

type Filter = 'pending' | 'done';

export default function TasksScreen() {
  const router = useRouter();
  const [filter, setFilter] = useState<Filter>('pending');
  const tasks = useTasks(filter);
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
