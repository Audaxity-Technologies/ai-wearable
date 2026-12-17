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
  useEditAction,
  usePendingActions,
  useRejectAction,
  useGoogleStatus,
} from '@/api/hooks';
import type { ActionResponse } from '@/api/types';
import {
  Badge,
  Button,
  Card,
  EmptyState,
  ErrorBanner,
  Loading,
  Quote,
  Row,
  Screen,
} from '@/ui/components';
import {
  alarmTimeFrom,
  describeOutcome,
  setAlarm,
} from '@/actions/alarm';
import { DatePrompt } from '@/ui/DatePrompt';
import { MessageCard } from '@/ui/MessageCard';
import { colors, space, type, themed } from '@/ui/theme';

const TYPE_LABEL: Record<string, string> = {
  reminder: 'Reminder',
  calendar_event: 'Calendar event',
  task: 'Task',
  email_draft: 'Email draft',
};

export default function ApprovalsScreen() {
  const pending = usePendingActions();
  const google = useGoogleStatus();
  const approve = useApproveAction();
  const reject = useRejectAction();
  const edit = useEditAction();
  const [clarifying, setClarifying] = useState<string | null>(null);
  const router = useRouter();
  const [working, setWorking] = useState<string | null>(null);

  async function onApprove(action: ActionResponse) {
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
      offerAlarm(result);
    } catch (error) {
      Alert.alert('Approval failed', String(error));
    } finally {
      setWorking(null);
    }
  }

  /**
   * Anything happening at a known hour can become an alarm.
   *
   * Deliberately NOT limited to reminders. A commitment with a confident
   * date and time becomes a `calendar_event`, not a `reminder` - so
   * "meeting tomorrow at three", the single most alarm-worthy thing the
   * app can hear, was offering nothing at all, while only the *uncertain*
   * ones did. What decides this is whether there is an hour, not what the
   * backend chose to call it.
   *
   * It also does not wait to be asked. Saying "set an alarm" is one way to
   * want one; having something at five o'clock is another, and the user
   * should not have to know the magic word.
   *
   * Approving the item is consent to record it, not consent to make the
   * phone shout in the morning, so the alarm is always a separate yes.
   */
  function offerAlarm(action: ActionResponse) {
    const at = alarmTimeFrom(action.payload);
    if (!at) return; // A day without an hour is not an alarm.

    const show = (hour: number) =>
      `${String(hour).padStart(2, '0')}:${String(at.minute).padStart(2, '0')}`;

    const fire = (hour: number) => () => {
      void setAlarm({
        date: action.payload.date,
        tz: action.payload.tz,
        hour,
        minute: at.minute,
        message: action.title,
      }).then((outcome) => {
        Alert.alert(
          outcome === 'sent' ? 'Alarm sent' : 'No alarm set',
          describeOutcome(outcome),
        );
      });
    };

    // When the half of the day is unknown, offer BOTH rather than a
    // default that is wrong half the time.
    //
    // This is the live case, not a hypothetical. "آج پانچ بجے" produced a
    // reminder titled "Interview at 5 PM" - the model read the context -
    // sitting on a parsed time of 05:00, because the words themselves
    // cannot settle it. One button saying 05:00 under a title saying 5 PM
    // is how somebody taps through and wakes at dawn.
    const unsure = action.needs_clarification && at.hour >= 1 && at.hour <= 11;

    if (unsure) {
      Alert.alert(
        `Set an alarm for ${action.title}?`,
        `The recording said ${show(at.hour)} with no morning or evening in ` +
          `it, so pick which one you meant.\n\nThis creates a real alarm ` +
          `you would have to delete yourself.`,
        [
          { text: 'No thanks', style: 'cancel' },
          { text: `${show(at.hour)} am`, onPress: fire(at.hour) },
          { text: `${show(at.hour + 12)} pm`, onPress: fire(at.hour + 12) },
        ],
      );
      return;
    }

    Alert.alert(
      `Set an alarm for ${show(at.hour)}?`,
      `${action.title} (${action.payload.date ?? 'date unknown'}).\n\nThis creates a real alarm in your clock app. ` +
        `You would have to delete it there yourself.`,
      [
        { text: 'No thanks', style: 'cancel' },
        { text: `Set ${show(at.hour)}`, onPress: fire(at.hour) },
      ],
    );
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
              <Card key={action.id}>
                <Row style={{ justifyContent: 'space-between' }}>
                  <Badge
                    label={TYPE_LABEL[action.type] ?? action.type}
                    color={colors.accent}
                  />
                  {action.needs_clarification ? (
                    <Badge label="date unclear" color={colors.warning} />
                  ) : null}
                </Row>

                <Text style={[type.heading, { marginTop: space.sm }]}>
                  {action.title}
                </Text>

                {action.payload.date ? (
                  <Text style={[type.body, { marginTop: space.xs }]}>
                    {action.payload.date}
                    {action.payload.time ? ` at ${action.payload.time}` : ''}
                  </Text>
                ) : action.payload.due_raw ? (
                  <Text style={[type.body, { marginTop: space.xs }]}>
                    &ldquo;{action.payload.due_raw}&rdquo; — needs a real date
                  </Text>
                ) : null}

                {clarifying === action.id ? (
                  <DatePrompt
                    raw={action.payload.due_raw}
                    busy={edit.isPending}
                    onCancel={() => setClarifying(null)}
                    onConfirm={async (date, time) => {
                      await edit.mutateAsync({
                        id: action.id,
                        patch: { date, time },
                      });
                      setClarifying(null);
                    }}
                  />
                ) : null}

                {/* Why this exists. The brief requires every proposal to
                    carry its justification. */}
                <Text style={[type.dim, { marginTop: space.sm }]}>
                  {action.reason}
                </Text>

                <Quote text={action.source_quote} />

                {action.needs_clarification && clarifying !== action.id ? (
                  <Button
                    title="Set a date"
                    variant="secondary"
                    onPress={() => setClarifying(action.id)}
                    style={{ marginTop: space.md }}
                  />
                ) : null}

                <Row style={{ marginTop: space.lg, gap: space.sm }}>
                  <Button
                    title="Approve"
                    onPress={() => void onApprove(action)}
                    loading={working === action.id && approve.isPending}
                    style={{ flex: 1 }}
                  />
                  <Button
                    title="Reject"
                    variant="danger"
                    onPress={() => onReject(action)}
                    loading={working === action.id && reject.isPending}
                    style={{ flex: 1 }}
                  />
                </Row>
                <Button
                  title="See the conversation"
                  variant="ghost"
                  onPress={() =>
                    router.push(`/conversation/${action.source_session_id}`)
                  }
                  style={{ marginTop: space.xs }}
                />
              </Card>
            ))}

            <View style={{ padding: space.md }}>
              <Text style={type.tiny}>
                {google.isPending || google.isError
                  ? 'Check Settings for the Google connection status before approving.'
                  : google.data?.connected
                    ? 'Approved calendar events and dated reminders are sent to your connected Google Calendar, including their source quote. Check the result after approving.'
                    : 'No Google account is connected. Approved calendar events and reminders are recorded in Audaxity only.'}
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
