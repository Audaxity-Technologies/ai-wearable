/**
 * A reminder, event or task waiting for a yes.
 *
 * The card says what approving will do, as switches, before it is approved:
 * ring an alarm, add to the calendar. Then it does it and says what happened.
 */

import { useState } from 'react';
import { StyleSheet, View } from 'react-native';

import { alarmTimeFrom } from '@/actions/alarm';
import { alarmLabel, dayLabel, MORNING } from '@/actions/carryOut';
import {
  addDays,
  asSaid,
  asStored,
  instantOf,
  nextDateFor,
  readings,
  wallClock,
  type ClockTime,
} from '@/actions/when';
import { useEditAction } from '@/api/hooks';
import type { ActionResponse } from '@/api/types';
import { ClashNote } from '@/plan/ClashNote';
import { clashesWith, endOf } from '@/plan/plan';
import { useAskAnotherTime, useMoveOther, usePlan } from '@/plan/usePlan';
import { ActionHead, ConfirmDrop, Why } from './actionCard';
import { Button, Card, ErrorBanner, Row } from './components';
import { DatePrompt } from './DatePrompt';
import { Icon, type IconName } from './Icon';
import { Tap } from './motion';
import { Text } from './Text';
import { colors, radius, space, type, themed } from './theme';

const TYPE_ICON: Record<string, IconName> = {
  reminder: 'notifications',
  calendar_event: 'event',
  task: 'task_alt',
  email_draft: 'mail',
  reschedule: 'update',
};

/** Read at render time: the pastels follow the theme. */
const TYPE_TINT = (): Record<string, string> => ({
  reminder: colors.butter,
  calendar_event: colors.sky,
  task: colors.mint,
  email_draft: colors.lilac,
  reschedule: colors.peach,
});

const TYPE_LABEL: Record<string, string> = {
  reminder: 'Reminder',
  calendar_event: 'Event',
  task: 'Task',
  email_draft: 'Email draft',
};

function Choice({
  icon,
  label,
  on,
  onPress,
}: {
  icon: IconName;
  label: string;
  on: boolean;
  onPress: () => void;
}) {
  return (
    <Tap
      accessibilityRole="switch"
      accessibilityState={{ checked: on }}
      accessibilityLabel={label}
      onPress={onPress}
      style={[styles.choice, on ? { backgroundColor: colors.butter } : null]}
    >
      <Icon name={icon} size={18} color={on ? colors.onPastel : colors.textDim} />
      <Text style={[type.dim, { color: on ? colors.onPastel : colors.textDim }]}>
        {on ? label : `${label} off`}
      </Text>
    </Tap>
  );
}

export function ReminderCard({
  action,
  busy,
  calendarIsGoogle,
  onApprove,
  onReject,
  onOpen,
}: {
  action: ActionResponse;
  busy: boolean;
  /** The server already writes to Google Calendar; a second copy here
   *  would show the event twice. */
  calendarIsGoogle: boolean;
  onApprove: (want: { alarm: boolean; calendar: boolean }) => void;
  onReject: () => void;
  onOpen: () => void;
}) {
  const edit = useEditAction();
  // Fixed while the card is up; a minute's drift does not matter here.
  const [now] = useState(() => Date.now());
  const [picking, setPicking] = useState(false);
  const [alarm, setAlarm] = useState(true);
  const [calendar, setCalendar] = useState(true);
  const [dropping, setDropping] = useState(false);

  const { date, time, due_raw: raw } = action.payload;
  // A later conversation moved an existing task; approving takes the date.
  const moved = action.payload.kind === 'reschedule';
  const clock = alarmTimeFrom(action.payload);
  // Asked for in Live, the hour was settled there, aloud.
  const guesses = action.edited || action.payload.via === 'live' ? [] : readings(raw, time);
  const unsettled = guesses.length > 0;
  // An alarm for this morning cannot ring. Say so, rather than approve it
  // into nothing.
  const ends = date ? instantOf(date, unsettled ? '23:59' : asStored(clock ?? MORNING), action.payload.tz) : null;
  const past = !!ends && ends.getTime() < now;

  // Said before the yes, not found out after it.
  const settled = !!date && !!clock && !unsettled && !past && !!ends;
  const start = settled ? ends.getTime() : 0;
  const plan = usePlan(settled ? wallClock(start).date : addDays(0), 9, settled);
  const other = useMoveOther();
  const message = useAskAnotherTime();
  const behind = plan.tasks.data?.find((t) => t.id === action.task_id);
  const wanted = { start, ...endOf(start, behind?.duration_min), key: behind ? `task-${behind.id}` : undefined };
  const clashes = settled
    ? clashesWith({ ...wanted, title: action.title, taskId: action.task_id }, plan.entries)
    : [];

  async function set(nextDate: string, nextTime?: string) {
    try {
      await edit.mutateAsync({ id: action.id, patch: { date: nextDate, time: nextTime } });
      setPicking(false);
    } catch {
      // Shown below from `edit.error`.
    }
  }

  const choose = (t: ClockTime) =>
    void set(date && !past ? date : nextDateFor(t), asStored(t));

  const kind = moved ? 'reschedule' : action.type;
  const flag = past ? 'Time has passed' : unsettled ? 'AM or PM?' : !date && action.type !== 'task' ? 'Needs a day' : null;

  return (
    <Card>
      <ActionHead
        icon={TYPE_ICON[kind] ?? 'notifications'}
        tint={TYPE_TINT()[kind] ?? colors.butter}
        label={moved ? 'Date change' : TYPE_LABEL[action.type] ?? action.type}
        title={action.title}
        flag={flag}
      />
      {date ? (
        <View style={styles.when}>
          <Icon name="schedule" size={18} color={colors.text} />
          <Text style={styles.whenText}>
            {dayLabel(date)}
            {clock && !unsettled ? `, ${asSaid(clock)}` : ''}
          </Text>
          {moved && action.payload.previous_date ? (
            <Text style={type.dim}>{`was ${dayLabel(action.payload.previous_date)}`}</Text>
          ) : null}
          <View style={{ flex: 1 }} />
          {!picking && !unsettled && !past ? (
            <Tap
              accessibilityLabel="Change the time"
              onPress={() => setPicking(true)}
              style={styles.change}
            >
              <Icon name="edit" size={15} color={colors.accent} />
              <Text style={styles.changeText}>Change</Text>
            </Tap>
          ) : null}
        </View>
      ) : null}
      {edit.isError ? <ErrorBanner message={String(edit.error)} /> : null}

      {picking ? (
        <DatePrompt
          raw={raw}
          date={past ? undefined : date}
          time={time}
          busy={edit.isPending}
          onCancel={() => setPicking(false)}
          onConfirm={(d, t) => void set(d, t)}
        />
      ) : unsettled ? (
        <View style={{ marginTop: space.md, gap: space.sm }}>
          <Text style={type.dim}>
            “{raw ?? time}”. Which one{past ? ', the next time it comes round' : ''}?
          </Text>
          <Row>
            {guesses.map((guess, i) => (
              <Button
                key={asStored(guess)}
                title={asSaid(guess)}
                variant={i === 0 ? 'primary' : 'secondary'}
                disabled={edit.isPending}
                onPress={() => choose(guess)}
                style={{ flex: 1 }}
              />
            ))}
          </Row>
          <Button title="Another time" variant="ghost" onPress={() => setPicking(true)} />
        </View>
      ) : past ? (
        <View style={{ marginTop: space.md, gap: space.sm }}>
          <Text style={type.dim}>That time has gone. Remind you when?</Text>
          <Row>
            <Button
              title={`Tomorrow, ${asSaid(clock ?? MORNING)}`}
              disabled={edit.isPending}
              onPress={() => void set(addDays(1), clock ? asStored(clock) : undefined)}
              style={{ flex: 1 }}
            />
            <Button
              title="Pick a time"
              variant="secondary"
              onPress={() => setPicking(true)}
              style={{ flex: 1 }}
            />
          </Row>
        </View>
      ) : !date ? (
        <Button title="Pick a time" onPress={() => setPicking(true)} style={{ marginTop: space.md }} />
      ) : null}

      {settled && !picking ? (
        <ClashNote
          wanted={wanted}
          clashes={clashes}
          entries={plan.entries}
          busy={edit.isPending || other.busy || message.busy || busy}
          onMove={(at) => {
            const to = wallClock(at, action.payload.tz);
            void set(to.date, to.time);
          }}
          onMoveOther={(entry, at) => void other.moveOther(entry, at)}
          onAsk={
            action.source_session_id
              ? (times) => message.askTo({ what: { action_id: action.id }, times, tz: action.payload.tz })
              : undefined
          }
          onAskOther={(entry, times) =>
            message.askTo({ what: { task_id: entry.task!.id }, times, tz: entry.task!.tz })
          }
          drafted={message.drafted}
        />
      ) : null}
      {other.error || message.error ? (
        <ErrorBanner message={String(other.error ?? message.error)} />
      ) : null}
      {other.said.map((line) => (
        <Text key={line} accessibilityLiveRegion="polite" style={[type.dim, { marginTop: space.sm }]}>
          {line}
        </Text>
      ))}

      {date && !unsettled && !picking && !past ? (
        <Row style={{ marginTop: space.md, flexWrap: 'wrap' }}>
          <Choice
            icon="alarm"
            label={alarmLabel(date, clock, action.payload.tz)}
            on={alarm}
            onPress={() => setAlarm(!alarm)}
          />
          {clock && !calendarIsGoogle ? (
            <Choice
              icon="calendar_month"
              label="Calendar"
              on={calendar}
              onPress={() => setCalendar(!calendar)}
            />
          ) : null}
        </Row>
      ) : null}

      {/* A reminder asked for while talking with Audaxity quotes nobody. */}
      <Why
        reason={action.reason}
        quote={action.source_quote}
        onOpen={action.source_session_id ? onOpen : undefined}
      />

      {dropping ? (
        <ConfirmDrop
          question="Reject this? It will not be suggested again."
          yes="Reject"
          busy={busy}
          onYes={onReject}
          onNo={() => setDropping(false)}
        />
      ) : (
        <Row style={{ marginTop: space.md }}>
          <Button
            title="Reject"
            variant="secondary"
            onPress={() => setDropping(true)}
            disabled={busy}
            style={{ flex: 1 }}
          />
          <Button
            title={clashes.length > 0 && !picking ? 'Keep both' : 'Approve'}
            onPress={() => onApprove({ alarm, calendar: calendar && !calendarIsGoogle })}
            loading={busy}
            // Approving without a day would record it and do nothing.
            disabled={picking || unsettled || past || (!date && action.type !== 'task')}
            style={{ flex: 2 }}
          />
        </Row>
      )}
    </Card>
  );
}

const styles = themed(() => StyleSheet.create({
  when: {
    flexDirection: 'row',
    alignItems: 'center',
    flexWrap: 'wrap',
    gap: space.sm,
    marginTop: space.md,
  },
  whenText: { fontSize: 16, lineHeight: 22, fontWeight: '600', color: colors.text },
  change: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    minHeight: 40,
    paddingHorizontal: space.md,
    borderRadius: radius.pill,
    backgroundColor: colors.accentSoft,
  },
  changeText: { fontSize: 13, fontWeight: '600', color: colors.accent },
  choice: {
    minHeight: 40,
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.sm,
    backgroundColor: colors.surfaceAlt,
    borderRadius: radius.pill,
    paddingHorizontal: space.md,
    paddingVertical: space.sm,
  },
}));
