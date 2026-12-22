/**
 * Approvals — the product's signature screen.
 *
 * Every card shows what will happen, *why* it was proposed, and the verbatim
 * words it came from. Nothing here has run: these are proposals, and the
 * backend will not execute any of them without the explicit approval this
 * screen sends.
 */

import { useRouter } from 'expo-router';
import { useState } from 'react';
import { RefreshControl, ScrollView, StyleSheet, View } from 'react-native';
import Animated, { FadeIn } from 'react-native-reanimated';
import { Text } from '@/ui/Text';

import {
  useApproveAction,
  usePendingActions,
  useRejectAction,
  useGoogleStatus,
} from '@/api/hooks';
import type { ActionResponse } from '@/api/types';
import { EmptyState, ErrorBanner, Loading, PageHeader, Screen } from '@/ui/components';
import { Icon } from '@/ui/Icon';
import { Appear, Tap } from '@/ui/motion';
import { carryOut } from '@/actions/carryOut';
import { MessageCard } from '@/ui/MessageCard';
import { ReminderCard } from '@/ui/ReminderCard';
import { alpha, colors, radius, space, type, themed } from '@/ui/theme';

export default function ApprovalsScreen() {
  const pending = usePendingActions();
  const google = useGoogleStatus();
  const approve = useApproveAction();
  const reject = useRejectAction();
  const router = useRouter();
  const [working, setWorking] = useState<string | null>(null);

  const [problem, setProblem] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ title: string; lines: string[] } | null>(null);

  async function onApprove(
    action: ActionResponse,
    want?: { alarm: boolean; calendar: boolean },
  ) {
    setWorking(action.id);
    setProblem(null);
    try {
      const result = await approve.mutateAsync(action.id);
      if (result.status === 'failed') {
        setProblem(result.execution_result ?? 'That could not be completed.');
        return;
      }
      const done = want ? await carryOut(result, want) : [];
      setNotice({ title: action.title, lines: done.length > 0 ? done : ['Approved.'] });
    } catch (error) {
      setProblem(String(error));
    } finally {
      setWorking(null);
    }
  }

  /** The card has already asked "are you sure" in place. */
  function onReject(action: ActionResponse) {
    setWorking(action.id);
    setProblem(null);
    reject
      .mutateAsync({ id: action.id, reason: 'rejected in app' })
      .catch((error: unknown) => setProblem(String(error)))
      .finally(() => setWorking(null));
  }

  const actions = pending.data?.actions ?? [];
  const needsClarification = pending.data?.needs_clarification_count ?? 0;
  const subtitle = pending.isLoading
    ? 'Loading…'
    : actions.length === 0
      ? 'Nothing happens without your yes'
      : `${actions.length} waiting for your yes${
          needsClarification > 0 ? ` · ${needsClarification} need a time` : ''
        }`;

  return (
    <Screen>
      <PageHeader title="Approvals" subtitle={subtitle} />
      {pending.isLoading ? (
        <Loading />
      ) : (
        <ScrollView
          contentContainerStyle={styles.container}
          keyboardShouldPersistTaps="handled"
          refreshControl={
            <RefreshControl
              refreshing={pending.isFetching}
              onRefresh={() => void pending.refetch()}
              tintColor={colors.textDim}
            />
          }
        >
          <View style={styles.column}>
            {notice ? (
              <Animated.View entering={FadeIn.duration(220)} style={styles.notice}>
                <Icon name="check_circle" size={20} color={colors.success} />
                <View style={{ flex: 1, gap: 2 }}>
                  <Text style={[type.body, { fontWeight: '600' }]}>{notice.title}</Text>
                  {notice.lines.map((line) => (
                    <Text key={line} style={type.dim}>
                      {line}
                    </Text>
                  ))}
                </View>
                <Tap accessibilityLabel="Dismiss" onPress={() => setNotice(null)} style={styles.dismiss}>
                  <Icon name="close" size={18} color={colors.textDim} />
                </Tap>
              </Animated.View>
            ) : null}
            {problem ? <ErrorBanner message={problem} /> : null}

            {pending.isError ? (
              <ErrorBanner message={String(pending.error)} onRetry={() => void pending.refetch()} />
            ) : actions.length === 0 ? (
              <EmptyState
                icon="inbox"
                tint={colors.butter}
                title="You’re all caught up"
                detail="Reminders, events and drafted messages from your conversations wait here for your yes. Nothing is ever carried out without it."
              />
            ) : (
              <>
                {actions.map((action, index) => (
                  <Appear key={action.id} index={index}>
                    {action.type === 'message' ? (
                      <MessageCard
                        action={action}
                        busy={working === action.id}
                        onSent={() => void onApprove(action)}
                        onSkip={() => onReject(action)}
                        onOpen={() => router.push(`/conversation/${action.source_session_id}`)}
                      />
                    ) : (
                      <ReminderCard
                        action={action}
                        busy={working === action.id}
                        calendarIsGoogle={google.data?.connected ?? false}
                        onApprove={(want) => void onApprove(action, want)}
                        onReject={() => onReject(action)}
                        onOpen={() => router.push(`/conversation/${action.source_session_id}`)}
                      />
                    )}
                  </Appear>
                ))}

                <View style={styles.foot}>
                  <Icon name="lock" size={14} color={colors.textFaint} />
                  <Text style={[type.tiny, { flex: 1 }]}>
                    {google.data?.connected
                      ? 'Events go to your connected Google Calendar. Alarms are set on this phone.'
                      : 'Approving sets the alarm and calendar entry on this phone. Messages are only ever sent by you.'}
                  </Text>
                </View>
              </>
            )}
          </View>
        </ScrollView>
      )}
    </Screen>
  );
}

const styles = themed(() => StyleSheet.create({
  container: { paddingHorizontal: space.lg, paddingTop: space.sm, paddingBottom: space.xxl },
  column: { width: '100%', maxWidth: 720, alignSelf: 'center' },
  notice: {
    flexDirection: 'row',
    alignItems: 'flex-start',
    gap: space.sm,
    padding: space.md,
    marginBottom: space.md,
    borderRadius: radius.lg,
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: alpha(colors.success, 0.5),
  },
  dismiss: { width: 36, height: 36, alignItems: 'center', justifyContent: 'center', marginTop: -6 },
  foot: { flexDirection: 'row', gap: space.sm, padding: space.md },
}));
