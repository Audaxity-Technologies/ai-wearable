/**
 * Put something in the plan, or change what is there.
 *
 * With `id`, an existing task; otherwise a new one, started from the gap that
 * was tapped (`date`, `time`). The clash is worked out as the time is picked,
 * so it is seen before anything is saved rather than after.
 *
 * With `reminder`, one asked for in Live. It has no task to change, so it can
 * only be taken away.
 */

import { useQueryClient } from '@tanstack/react-query';
import { randomUUID } from 'expo-crypto';
import { useLocalSearchParams, useRouter } from 'expo-router';
import { useState } from 'react';
import { KeyboardAvoidingView, Platform, ScrollView, StyleSheet, TextInput, View } from 'react-native';

import { phone } from '@/../modules/phone-actions';
import { alarmLabel, carryOut, dayLabel } from '@/actions/carryOut';
import { alarmTimeFrom } from '@/actions/alarm';
import { removalQuestion, timed } from '@/actions/moveTask';
import { addDays, asSaid, instantOf, wallClock } from '@/actions/when';
import type { ActionResponse, TaskResponse } from '@/api/types';
import { ClashNote } from '@/plan/ClashNote';
import { clashesWith, endOf, GUESS_MIN, lengthSaid } from '@/plan/plan';
import {
  useAskAnotherTime,
  useCreateTask,
  useMoveOther,
  useMoveTask,
  usePlan,
  useRemoveReminder,
  useRemoveTask,
  type TaskPatch,
} from '@/plan/usePlan';
import { ConfirmDrop } from '@/ui/actionCard';
import { Button, Card, EmptyState, ErrorBanner, Loading, Row, Screen } from '@/ui/components';
import { DatePrompt } from '@/ui/DatePrompt';
import { Icon } from '@/ui/Icon';
import { Tap } from '@/ui/motion';
import { Text } from '@/ui/Text';
import { colors, radius, space, themed, type } from '@/ui/theme';

const LENGTHS = [15, 30, 60, 90, 120, 180];
const HERE = () => Intl.DateTimeFormat().resolvedOptions().timeZone;

function Pick({ label, on, role, onPress }: { label: string; on: boolean; role: 'radio' | 'switch'; onPress: () => void }) {
  return (
    <Tap
      accessibilityRole={role}
      accessibilityState={{ checked: on }}
      accessibilityLabel={label}
      onPress={onPress}
      style={[styles.pick, on ? { backgroundColor: colors.butter } : null]}
    >
      <Text style={[styles.pickText, on ? { color: colors.onPastel } : null]}>{label}</Text>
    </Tap>
  );
}

export default function PlanItemScreen() {
  const { id, reminder, date, time } = useLocalSearchParams<{
    id?: string;
    reminder?: string;
    date?: string;
    time?: string;
  }>();
  const { tasks, spoken } = usePlan(addDays(0), 1, !!reminder);
  if (reminder) {
    const action = spoken.data?.find((a) => a.id === reminder);
    if (spoken.isLoading) return <Loading />;
    return action ? <Reminder action={action} /> : <Gone />;
  }
  if (!id) return <Form date={date} time={time} />;
  const task = tasks.data?.find((t) => t.id === id);
  if (tasks.isLoading) return <Loading />;
  return task ? (
    <Form key={task.id} task={task} />
  ) : (
    <Gone />
  );
}

const Gone = () => (
  <Screen>
    <EmptyState icon="task_alt" title="This one is no longer open" detail="It was finished or removed." />
  </Screen>
);

function useLeave() {
  const router = useRouter();
  return () => (router.canGoBack() ? router.back() : router.replace('/tasks'));
}

/** Remove, asked twice, with what goes along said the second time. */
function Remove({ question, busy, disabled, onYes }: {
  question: string;
  busy: boolean;
  disabled?: boolean;
  onYes: () => void;
}) {
  const [asking, setAsking] = useState(false);
  return asking ? (
    <ConfirmDrop question={question} yes="Remove" busy={busy} onYes={onYes} onNo={() => setAsking(false)} />
  ) : (
    <Button title="Remove" variant="danger" disabled={disabled} onPress={() => setAsking(true)} />
  );
}

function Reminder({ action }: { action: ActionResponse }) {
  const leave = useLeave();
  const remove = useRemoveReminder();
  const { date } = action.payload;
  const clock = alarmTimeFrom(action.payload);
  return (
    <Screen>
      <ScrollView contentContainerStyle={styles.container}>
        <View style={styles.column}>
          <Card style={styles.card}>
            <Text style={type.heading}>{action.title}</Text>
            <Text style={[type.body, { marginTop: space.xs }]}>
              {dayLabel(date)}
              {clock ? `, ${asSaid(clock)}` : ''}
            </Text>
            <Text style={[type.dim, { marginTop: space.sm }]}>
              A reminder you said yes to. To change the time, remove it and add it again.
            </Text>
          </Card>
          {remove.error ? <ErrorBanner message={String(remove.error)} /> : null}
          <Remove
            question={removalQuestion(timed(action))}
            busy={remove.isPending}
            onYes={() => remove.mutate(action, { onSuccess: leave })}
          />
        </View>
      </ScrollView>
    </Screen>
  );
}

function Form({ task, date: startDate, time: startTime }: { task?: TaskResponse; date?: string; time?: string }) {
  const router = useRouter();
  const queries = useQueryClient();
  const create = useCreateTask();
  const move = useMoveTask();
  const remove = useRemoveTask();
  const other = useMoveOther();
  const message = useAskAnotherTime();
  // Kept for the life of the form, so trying again cannot add it twice.
  const [newId] = useState(() => randomUUID());
  const [now] = useState(() => Date.now());
  const [title, setTitle] = useState(task?.title ?? '');
  const [date, setDate] = useState<string | undefined>(task?.due_date ?? startDate);
  const [time, setTime] = useState<string | undefined>((task?.due_time ?? startTime)?.slice(0, 5));
  const [minutes, setMinutes] = useState<number | null>(task?.duration_min ?? null);
  const [picking, setPicking] = useState(!(task?.due_date ?? startDate));
  const [alarm, setAlarm] = useState(true);
  const [calendar, setCalendar] = useState(true);
  const [done, setDone] = useState<string[] | null>(null);
  const [saving, setSaving] = useState(false);

  const tz = task?.tz ?? HERE();
  const at = date ? instantOf(date, time ?? '23:59', tz) : null;
  const past = !!at && at.getTime() < now;
  const start = time && at ? at.getTime() : null;
  const wanted = start === null ? null : { start, ...endOf(start, minutes), key: task ? `task-${task.id}` : undefined };

  // Asked about from the day chosen, with a week after it to look for room.
  const from = start === null ? addDays(0) : wallClock(start).date;
  const { entries } = usePlan(from, 9, start !== null);
  const clashes = wanted && !past ? clashesWith({ ...wanted, taskId: task?.id }, entries) : [];

  // The message is about the time the other person knows, not one just picked.
  const asked = !!task && date === task.due_date && time === task.due_time?.slice(0, 5);
  const withOthers = !!task && !task.by_hand && task.source_session_ids.length > 0;

  const [hour, minute] = (time ?? '').split(':').map(Number);
  const clock = time ? asSaid({ hour, minute }) : null;
  const failed = create.error ?? move.error ?? remove.error ?? other.error ?? message.error;
  const canCalendar = Platform.OS === 'android' && !!phone;

  const leave = useLeave();

  function setStart(next: number) {
    const to = wallClock(next, tz);
    setDate(to.date);
    setTime(to.time);
  }

  async function save() {
    setSaving(true);
    try {
      let lines: string[] = [];
      if (task) {
        const patch: TaskPatch = {};
        if (title.trim() !== task.title) patch.title = title.trim();
        if (date && date !== task.due_date) patch.due_date = date;
        if (time && time !== task.due_time?.slice(0, 5)) patch.due_time = time;
        if (minutes && minutes !== task.duration_min) patch.duration_min = minutes;
        if (Object.keys(patch).length > 0) lines = await move.mutateAsync({ task, patch });
      } else {
        const made = await create.mutateAsync({
          id: newId, title: title.trim(), tz, due_date: date, due_time: time, duration_min: minutes ?? undefined,
        });
        if (date && Platform.OS !== 'web') {
          lines = await carryOut(
            {
              id: made.id, title: made.title, task_id: made.id, minutes,
              payload: { date, tz, ...(time ? { time } : {}) },
            },
            { alarm, calendar: calendar && !!time && canCalendar },
          );
          void queries.invalidateQueries({ queryKey: ['calendar'] });
        }
      }
      if (lines.length > 0) setDone(lines);
      else leave();
    } catch {
      // Shown below from the mutation's error.
    } finally {
      setSaving(false);
    }
  }

  if (done) {
    return (
      <Screen>
        <View style={styles.container}>
          <Card>
            <Row style={{ alignItems: 'flex-start' }}>
              <Icon name="check_circle" size={22} color={colors.success} />
              <View style={{ flex: 1, gap: space.xs }}>
                <Text style={type.heading}>{title.trim()}</Text>
                {date ? (
                  <Text style={type.body}>
                    {dayLabel(date)}
                    {clock ? `, ${clock}` : ''}
                  </Text>
                ) : null}
                {done.map((line) => (
                  <Text key={line} style={type.dim}>
                    {line}
                  </Text>
                ))}
              </View>
            </Row>
            <Button title="Done" onPress={leave} style={{ marginTop: space.lg }} />
          </Card>
        </View>
      </Screen>
    );
  }

  return (
    <Screen>
      <KeyboardAvoidingView style={{ flex: 1 }} behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
        <ScrollView contentContainerStyle={styles.container} keyboardShouldPersistTaps="handled">
          <View style={styles.column}>
            <TextInput
              value={title}
              onChangeText={setTitle}
              autoFocus={!task}
              maxLength={300}
              accessibilityLabel="What is it?"
              placeholder="What is it?"
              placeholderTextColor={colors.textFaint}
              style={styles.input}
            />

            <Card style={styles.card}>
              <Text style={type.label}>When</Text>
              {picking ? (
                <DatePrompt
                  date={past ? undefined : date}
                  time={time}
                  onCancel={() => setPicking(false)}
                  onConfirm={(d, t) => {
                    setDate(d);
                    setTime(t ?? time);
                    setPicking(false);
                  }}
                />
              ) : (
                <Row style={{ marginTop: space.sm, flexWrap: 'wrap' }}>
                  <Text style={styles.when}>
                    {date ? `${dayLabel(date)}${clock ? `, ${clock}` : ', any time'}` : 'No day yet'}
                  </Text>
                  <View style={{ flex: 1 }} />
                  <Pick role="switch" label={date ? 'Change' : 'Pick a day'} on={false} onPress={() => setPicking(true)} />
                </Row>
              )}
              {past && !picking ? (
                <Text style={[type.dim, { marginTop: space.sm, color: colors.warning }]}>
                  That time has already gone.
                </Text>
              ) : null}
            </Card>

            {time && !picking ? (
              <Card style={styles.card}>
                <Text style={type.label}>How long</Text>
                <View style={styles.picks} accessibilityRole="radiogroup">
                  {LENGTHS.map((m) => (
                    <Pick role="radio" key={m} label={lengthSaid(m)} on={minutes === m} onPress={() => setMinutes(m)} />
                  ))}
                </View>
                {minutes === null ? (
                  <Text style={[type.dim, { marginTop: space.sm }]}>
                    Not sure is fine. The plan keeps {lengthSaid(GUESS_MIN)} for it and says it’s a guess.
                  </Text>
                ) : null}
              </Card>
            ) : null}

            {wanted && !picking ? (
              <ClashNote
                wanted={wanted}
                clashes={clashes}
                entries={entries}
                busy={other.busy || message.busy || saving}
                onMove={setStart}
                onMoveOther={(entry, to) => void other.moveOther(entry, to)}
                onAsk={
                  asked && withOthers
                    ? (times) => message.askTo({ what: { task_id: task.id }, times, tz })
                    : undefined
                }
                onAskOther={(entry, times) =>
                  message.askTo({ what: { task_id: entry.task!.id }, times, tz: entry.task!.tz })
                }
                drafted={message.drafted}
                onOpenDraft={() => router.push('/approvals')}
              />
            ) : null}
            {other.said.map((line) => (
              <Text key={line} accessibilityLiveRegion="polite" style={type.dim}>
                {line}
              </Text>
            ))}

            {!task && date && !picking && !past && Platform.OS !== 'web' ? (
              <View style={styles.picks}>
                <Pick
                  role="switch"
                  label={`${alarmLabel(date, time ? { hour, minute } : null, tz)}${alarm ? '' : ' off'}`}
                  on={alarm}
                  onPress={() => setAlarm(!alarm)}
                />
                {time && canCalendar ? (
                  <Pick
                    role="switch"
                    label={`My calendar${calendar ? '' : ' off'}`}
                    on={calendar}
                    onPress={() => setCalendar(!calendar)}
                  />
                ) : null}
              </View>
            ) : null}

            {failed ? <ErrorBanner message={String(failed)} /> : null}

            <Button
              title={clashes.length > 0 ? 'Save, keep both' : 'Save'}
              onPress={() => void save()}
              loading={saving}
              disabled={!title.trim() || picking || (past && date !== task?.due_date) || other.busy || remove.isPending}
            />
            {task ? (
              <Remove
                question={removalQuestion(task)}
                busy={remove.isPending}
                disabled={saving}
                onYes={() => remove.mutate(task, { onSuccess: leave })}
              />
            ) : null}
          </View>
        </ScrollView>
      </KeyboardAvoidingView>
    </Screen>
  );
}

const styles = themed(() =>
  StyleSheet.create({
    container: { padding: space.lg, paddingBottom: space.xxl },
    column: { width: '100%', maxWidth: 720, alignSelf: 'center', gap: space.md },
    input: {
      minHeight: 56,
      paddingHorizontal: space.lg,
      fontSize: 17,
      color: colors.text,
      borderRadius: radius.lg,
      backgroundColor: colors.surface,
    },
    card: { marginBottom: 0 },
    when: { fontSize: 16, lineHeight: 22, fontWeight: '600', color: colors.text },
    picks: { flexDirection: 'row', flexWrap: 'wrap', gap: space.sm, marginTop: space.sm },
    pick: {
      minHeight: 44,
      justifyContent: 'center',
      paddingHorizontal: space.lg,
      borderRadius: radius.pill,
      backgroundColor: colors.surfaceAlt,
    },
    pickText: { fontSize: 14, fontWeight: '600', color: colors.text },
  }),
);
