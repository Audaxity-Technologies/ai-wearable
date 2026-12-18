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
import {
  Alert,
  RefreshControl,
  ScrollView,
  StyleSheet,
  View,
} from 'react-native';
import { Text } from '@/ui/Text';

import {
  useApproveAction,
  usePendingActions,
  useRejectAction,
  useGoogleStatus,
} from '@/api/hooks';
import type { ActionResponse } from '@/api/types';
import {
  EmptyState,
  ErrorBanner,
  Loading,
  Screen,
} from '@/ui/components';
import { carryOut } from '@/actions/carryOut';
import { MessageCard } from '@/ui/MessageCard';
import { ReminderCard } from '@/ui/ReminderCard';
import { colors, space, type, themed } from '@/ui/theme';

export default function ApprovalsScreen() {
  const pending = usePendingActions();
  const google = useGoogleStatus();
  const approve = useApproveAction();
  const reject = useRejectAction();
  const router = useRouter();
  const [working, setWorking] = useState<string | null>(null);

  async function onApprove(
    action: ActionResponse,
    want?: { alarm: boolean; calendar: boolean },
  ) {
    setWorking(action.id);
    try {
      const result = await approve.mutateAsync(action.id);
      if (result.status === 'failed') {
        Alert.alert(
          'Could not complete',
          result.execution_result ?? 'The action failed.',
        );
        return;
      }
      if (want) {
        const done = await carryOut(result, want);
        if (done.length > 0) Alert.alert(action.title, done.join('\n\n'));
      }
    } catch (error) {
      Alert.alert('Approval failed', String(error));
    } finally {
      setWorking(null);
    }
  }

  function onReject(action: ActionResponse) {
    Alert.alert(
      'Reject this?',
      `"${action.title}" will not be proposed again.`,
      [
        { text: 'Cancel', style: 'cancel' },
        {
          text: 'Reject',
          style: 'destructive',
          onPress: () => {
            setWorking(action.id);
            reject
              .mutateAsync({ id: action.id, reason: 'rejected in app' })
              .finally(() => setWorking(null));
          },
        },
      ],
    );
  }

  if (pending.isLoading) return <Loading label="Loading proposals…" />;

  const actions = pending.data?.actions ?? [];
  const needsClarification = pending.data?.needs_clarification_count ?? 0;

  return (
    <Screen>
      <ScrollView
        contentContainerStyle={styles.container}
        refreshControl={
          <RefreshControl
            refreshing={pending.isFetching}
            onRefresh={() => void pending.refetch()}
            tintColor={colors.textDim}
          />
        }
      >
        {pending.isError ? (
          <ErrorBanner message={String(pending.error)} />
        ) : null}

        {actions.length === 0 ? (
          <EmptyState
            title="Nothing waiting"
            detail="Drafted messages, reminders, calendar events and tasks appear here after a conversation is processed. Nothing is ever carried out without your approval."
          />
        ) : (
          <>
            <Text style={[type.dim, { marginBottom: space.sm }]}>
              {actions.length} awaiting your decision
              {needsClarification > 0
                ? ` · ${needsClarification} need a date confirmed`
                : ''}
            </Text>

            {actions.map((action) => action.type === 'message' ? (
              <MessageCard
                key={action.id}
                action={action}
                busy={working === action.id}
                onSent={() => void onApprove(action)}
                onSkip={() => onReject(action)}
                onOpen={() =>
                  router.push(`/conversation/${action.source_session_id}`)
                }
              />
            ) : (
              <ReminderCard
                key={action.id}
                action={action}
                busy={working === action.id}
                calendarIsGoogle={google.data?.connected ?? false}
                onApprove={(want) => void onApprove(action, want)}
                onReject={() => onReject(action)}
                onOpen={() =>
                  router.push(`/conversation/${action.source_session_id}`)
                }
              />
            ))}

            <View style={{ padding: space.md }}>
              <Text style={type.tiny}>
                {google.data?.connected
                  ? 'Events go to your connected Google Calendar. Alarms are set on this phone.'
                  : 'Approving sets the alarm and calendar entry on this phone. Messages are only ever sent by you.'}
              </Text>
            </View>
          </>
        )}
      </ScrollView>
    </Screen>
  );
}

const styles = themed(() => StyleSheet.create({
  container: { padding: space.lg, paddingBottom: space.xxl },
}));
