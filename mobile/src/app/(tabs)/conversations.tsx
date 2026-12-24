import { useRouter } from 'expo-router';
import { Appear, Tap } from '@/ui/motion';
import {
  RefreshControl,
  ScrollView,
  StyleSheet,
} from 'react-native';
import { Text } from '@/ui/Text';
import { Icon } from '@/ui/Icon';

import { audioImportAvailable } from '@/../modules/share-intent';
import { useSessions } from '@/api/hooks';
import { useSettings } from '@/store/settings';
import type { SessionSummary } from '@/api/types';
import {
  Badge,
  Card,
  EmptyState,
  ErrorBanner,
  Loading,
  Row,
  Screen,
} from '@/ui/components';
import {
  colors,
  formatDate,
  formatDuration,
  formatTime,
  languageName,
  radius,
  space,
  statusLabel,
  type,
  themed
} from '@/ui/theme';

function statusColor(status: string): string {
  if (status === 'ready') return colors.success;
  if (status === 'failed') return colors.danger;
  if (status === 'analyzed_degraded') return colors.warning;
  return colors.accent;
}

/** Group by day so a scroll reads like a diary rather than a log. */
function groupByDay(sessions: SessionSummary[]) {
  const groups = new Map<string, SessionSummary[]>();
  for (const session of sessions) {
    const key = formatDate(session.started_at) || 'Undated';
    const list = groups.get(key) ?? [];
    list.push(session);
    groups.set(key, list);
  }
  return [...groups.entries()];
}

export default function ConversationsScreen() {
  const sessions = useSessions();
  const router = useRouter();
  const importCalls = useSettings((s) => s.importCalls);

  if (sessions.isLoading) return <Loading label="Loading conversations…" />;

  const data = sessions.data ?? [];

  return (
    <Screen>
      <ScrollView
        contentContainerStyle={styles.container}
        refreshControl={
          <RefreshControl
            refreshing={sessions.isFetching}
            onRefresh={() => void sessions.refetch()}
            tintColor={colors.textDim}
          />
        }
      >
        {sessions.isError ? (
          <ErrorBanner message={String(sessions.error)} />
        ) : null}

        {audioImportAvailable ? (
          <Tap onPress={() => router.push(importCalls ? '/import' : '/calls')} style={styles.importRow}>
            <Icon name="call" size={20} color={colors.textDim} />
            <Text style={[type.body, { flex: 1 }]}>
              {importCalls ? 'Add a recording by hand' : 'Remember every phone call'}
            </Text>
            <Icon name="chevron_right" size={20} color={colors.textFaint} />
          </Tap>
        ) : null}

        {data.length === 0 ? (
          <EmptyState
            icon="forum"
            tint={colors.lilac}
            title="No conversations yet"
            detail="Tap the record button on Home. Each conversation appears here once it has been transcribed."
          />
        ) : (
          groupByDay(data).map(([day, items]) => (
            <Fragment key={day} day={day} items={items} router={router} />
          ))
        )}
      </ScrollView>
    </Screen>
  );
}

function Fragment({
  day,
  items,
  router,
}: {
  day: string;
  items: SessionSummary[];
  router: ReturnType<typeof useRouter>;
}) {
  return (
    <>
      <Text style={[type.dim, styles.dayHeading]}>{day}</Text>
      {items.map((session, i) => (
        <Appear key={session.id} index={i}>
        <Tap
          onPress={() => router.push(`/conversation/${session.id}`)}
        >
          <Card>
            <Row style={{ justifyContent: 'space-between' }}>
              <Text style={type.dim}>{formatTime(session.started_at)}</Text>
              <Badge
                label={statusLabel(session.status)}
                color={statusColor(session.status)}
              />
            </Row>
            <Text style={[type.heading, { marginTop: space.xs }]}>
              {session.title ?? 'Untitled conversation'}
            </Text>
            <Text style={[type.dim, { marginTop: space.xs }]}>
              {formatDuration(session.duration_s)}
              {session.language ? ` · ${languageName(session.language)}` : ''}
            </Text>
            {session.status === 'failed' && session.error ? (
              <Text style={[type.dim, { marginTop: space.xs, color: colors.danger }]}>
                {session.failed_stage}: {session.error}
              </Text>
            ) : null}
          </Card>
        </Tap>
        </Appear>
      ))}
    </>
  );
}

const styles = themed(() => StyleSheet.create({
  container: { padding: space.lg, paddingBottom: space.xxl },
  importRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.md,
    minHeight: 52,
    paddingHorizontal: space.lg,
    marginBottom: space.md,
    borderRadius: radius.lg,
    borderWidth: StyleSheet.hairlineWidth,
    borderColor: colors.border,
    backgroundColor: colors.surface,
  },
  dayHeading: {
    textTransform: 'uppercase',
    letterSpacing: 1,
    marginBottom: space.sm,
    marginTop: space.sm,
  },
}));
