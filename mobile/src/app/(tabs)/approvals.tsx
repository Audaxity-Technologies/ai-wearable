/**
 * Approvals — the product's signature screen.
 *
 * Every card shows what will happen, *why* it was proposed, and the verbatim
 * words it came from. Nothing here has run: these are proposals, and the
 * backend will not execute any of them without the explicit approval this
 * screen sends.
 */

import { useQueryClient } from '@tanstack/react-query';
import { useRouter } from 'expo-router';
import { useState } from 'react';
import { RefreshControl, ScrollView, StyleSheet, View } from 'react-native';
import Animated, { FadeIn } from 'react-native-reanimated';
import { Text } from '@/ui/Text';

import {
  useApi,
  useApproveAction,
  usePendingActions,
  useRejectAction,
  useGoogleStatus,
  useTasks,
} from '@/api/hooks';
import type { ActionResponse } from '@/api/types';
import { Button, Card, EmptyState, ErrorBanner, Loading, PageHeader, Row, Screen } from '@/ui/components';
import { Icon } from '@/ui/Icon';
import { Appear, Tap } from '@/ui/motion';
import { liveVoice } from '@/../modules/live-voice';
import { carryOut } from '@/actions/carryOut';
import { itIsThere, setItAgain, useCarried } from '@/actions/waiting';
import { MessageCard } from '@/ui/MessageCard';
import { ReminderCard } from '@/ui/ReminderCard';
import { alpha, colors, radius, space, type, themed } from '@/ui/theme';

export default function ApprovalsScreen() {
  const pending = usePendingActions();
  const google = useGoogleStatus();
  const approve = useApproveAction();
  const reject = useRejectAction();
  const router = useRouter();
  const queries = useQueryClient();
  const tasks = useTasks('pending');
  const [working, setWorking] = useState<string | null>(null);

  const [problem, setProblem] = useState<string | null>(null);
  const api = useApi();
  const carried = useCarried((s) => s.done);
  const unsure = useCarried((s) => s.unsure);
  const clearCarried = useCarried((s) => s.clear);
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
      // How long it takes is kept on the task behind it, when that was said.
      const minutes = tasks.data?.find((t) => t.id === action.task_id)?.duration_min;
      const done = want ? await carryOut({ ...result, minutes }, want) : [];
      if (want?.calendar) void queries.invalidateQueries({ queryKey: ['calendar'] });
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

            {/* Approved in a talk, and set just now. */}
            {carried.map((c) => (
              <Animated.View key={c.id} entering={FadeIn.duration(220)} style={styles.notice}>
                <Icon name="check_circle" size={20} color={colors.success} />
                <View style={{ flex: 1, gap: 2 }}>
                  <Text style={[type.body, { fontWeight: '600' }]}>{c.title}</Text>
                  {c.lines.map((line) => (
                    <Text key={line} style={type.dim}>
                      {line}
                    </Text>
                  ))}
                </View>
                <Tap accessibilityLabel="Dismiss" onPress={() => clearCarried(c.id)} style={styles.dismiss}>
                  <Icon name="close" size={18} color={colors.textDim} />
                </Tap>
              </Animated.View>
            ))}
            {unsure.map((action) => (
              <Card key={action.id}>
                <Text style={type.heading}>Was this one set?</Text>
                <Text style={[type.body, { marginTop: space.xs }]}>{action.title}</Text>
                <Text style={[type.dim, { marginTop: space.xs }]}>
                  You approved it by voice, but the app closed while setting it.
                  Look in your clock app before setting it again.
                </Text>
                <Row style={{ gap: space.sm, marginTop: space.md }}>
                  <Button title="It’s there" variant="secondary" onPress={() => void itIsThere(api!, action)} style={{ flex: 1 }} />
                  <Button title="Set it again" onPress={() => void setItAgain(api!, action)} style={{ flex: 1 }} />
                </Row>
              </Card>
            ))}

            {liveVoice?.send && actions.length > 0 ? (
              <Tap
                accessibilityRole="button"
                accessibilityLabel="Go through them by voice"
                onPress={() => router.push('/talk?about=approvals')}
                style={styles.voice}
              >
                <Icon name="graphic_eq" size={20} color={colors.onPastel} />
                <Text style={styles.voiceText}>Go through them by voice</Text>
              </Tap>
            ) : null}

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
  voice: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: space.sm,
    minHeight: 48,
    marginBottom: space.md,
    borderRadius: radius.pill,
    backgroundColor: colors.lilac,
  },
  voiceText: { fontSize: 15, fontWeight: '600', color: colors.onPastel },
  dismiss: { width: 36, height: 36, alignItems: 'center', justifyContent: 'center', marginTop: -6 },
  foot: { flexDirection: 'row', gap: space.sm, padding: space.md },
}));
