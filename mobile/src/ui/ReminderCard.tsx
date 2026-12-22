/**
 * A reminder, event or task waiting for a yes.
 *
 * The card says what approving will do, as switches, before it is approved:
 * ring an alarm, add to the calendar. Then it does it and says what happened.
 */

import { useState } from 'react';
import { StyleSheet, View } from 'react-native';

import { alarmTimeFrom } from '@/actions/alarm';
import { dayLabel, MORNING } from '@/actions/carryOut';
import {
  addDays,
  asSaid,
  asStored,
  instantOf,
  nextDateFor,
  readings,
  type ClockTime,
} from '@/actions/when';
import { useEditAction } from '@/api/hooks';
import type { ActionResponse } from '@/api/types';
import { Badge, Button, Card, ErrorBanner, Quote, Row } from './components';
import { DatePrompt } from './DatePrompt';
import { Icon, type IconName } from './Icon';
import { Tap } from './motion';
import { Text } from './Text';
import { colors, radius, space, type, themed } from './theme';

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

  const { date, time, due_raw: raw } = action.payload;
  // A later conversation moved an existing task; approving takes the date.
  const moved = action.payload.kind === 'reschedule';
  const clock = alarmTimeFrom(action.payload);
  const guesses = action.edited ? [] : readings(raw, time);
  const unsettled = guesses.length > 0;
  // An alarm for this morning cannot ring. Say so, rather than approve it
  // into nothing.
  const ends = date ? instantOf(date, unsettled ? '23:59' : asStored(clock ?? MORNING), action.payload.tz) : null;
  const past = !!ends && ends.getTime() < now;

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

  return (
    <Card>
      <Row style={{ justifyContent: 'space-between' }}>
        <Badge
          label={moved ? 'Date change' : TYPE_LABEL[action.type] ?? action.type}
          color={colors.accent}
        />
        {!date || unsettled || past ? (
          <Badge label={past ? 'time has passed' : unsettled ? 'am or pm?' : 'needs a day'} color={colors.warning} />
        ) : null}
      </Row>

      <Text style={[type.heading, { marginTop: space.sm }]}>{action.title}</Text>
      {date ? (
        <Text style={[type.body, { marginTop: space.xs }]}>
          {dayLabel(date)}
          {clock && !unsettled ? `, ${asSaid(clock)}` : ''}
        </Text>
      ) : null}
      {moved && action.payload.previous_date ? (
        <Text style={[type.dim, { marginTop: space.xs }]}>
          {`Was ${dayLabel(action.payload.previous_date)}`}
        </Text>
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
      ) : (
        <Button
          title={date ? 'Change the time' : 'Pick a time'}
          variant={date ? 'ghost' : 'primary'}
          onPress={() => setPicking(true)}
          style={{ marginTop: space.sm }}
        />
      )}

      <Text style={[type.dim, { marginTop: space.sm }]}>{action.reason}</Text>
      {/* A reminder asked for while talking with Audaxity quotes nobody. */}
      {action.source_quote ? <Quote text={action.source_quote} /> : null}

      {date && !unsettled && !picking && !past ? (
        <Row style={{ marginTop: space.md, flexWrap: 'wrap' }}>
          <Choice
            icon="alarm"
            label={clock ? `Alarm ${asSaid(clock)}` : `Reminder ${asSaid(MORNING)}`}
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

      <Row style={{ marginTop: space.md }}>
        <Button
          title="Approve"
          onPress={() => onApprove({ alarm, calendar: calendar && !calendarIsGoogle })}
          loading={busy}
          // Approving without a day would record it and do nothing.
          disabled={picking || unsettled || past || (!date && action.type !== 'task')}
          style={{ flex: 1 }}
        />
        <Button
          title="Reject"
          variant="danger"
          onPress={onReject}
          disabled={busy}
          style={{ flex: 1 }}
        />
      </Row>
      {action.source_session_id ? (
        <Button
          title="See the conversation"
          variant="ghost"
          onPress={onOpen}
          style={{ marginTop: space.xs }}
        />
      ) : null}
    </Card>
  );
}

const styles = themed(() => StyleSheet.create({
  choice: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.sm,
    backgroundColor: colors.surfaceAlt,
    borderRadius: radius.pill,
    paddingHorizontal: space.md,
    paddingVertical: space.sm,
  },
}));
