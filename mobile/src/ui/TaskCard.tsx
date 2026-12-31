/**
 * One task, wherever it is shown: the Tasks tab, or the conversation it was
 * said in.
 *
 * Done and important are one tap. Opening it gives the rest: put it in the
 * phone's calendar, move the date, remove it, and the words it came from.
 */

import { useRouter } from 'expo-router';
import { useState } from 'react';
import { StyleSheet, View } from 'react-native';
import Animated, { FadeIn, LinearTransition } from 'react-native-reanimated';

import { addTaskToCalendar, calendarSlot } from '@/actions/carryOut';
import { alarmMayRing } from '@/actions/moveTask';
import {
  useCompleteTask,
  useMarkImportant,
  useSetTaskOwner,
} from '@/api/hooks';
import type { OwnerEvidence, TaskResponse } from '@/api/types';
import { useMoveTask, useRemoveTask } from '@/plan/usePlan';
import { useIsMe } from '@/store/useIsMe';
import { ConfirmDrop } from './actionCard';
import { ActBadge, ErrorBanner, Quote } from './components';
import { DatePrompt } from './DatePrompt';
import { Icon, type IconName } from './Icon';
import { Tap } from './motion';
import { Text } from './Text';
import { alpha, colors, formatDue, radius, space, type, themed } from './theme';

function Action({ icon, label, onPress }: { icon: IconName; label: string; onPress: () => void }) {
  return (
    <Tap accessibilityRole="button" accessibilityLabel={label} onPress={onPress} style={styles.action}>
      <Icon name={icon} size={17} color={colors.textDim} />
      <Text style={styles.actionText}>{label}</Text>
    </Tap>
  );
}

/**
 * How an owner reads, and how sure we are.
 *
 * `self` is the account holder. It stays the literal string "self" all the
 * way from extraction so that nothing has to know the user's name, and is
 * rendered here - the one place that should decide what it looks like.
 */
function ownerLabel(task: TaskResponse, isMe: (name: string) => boolean): string {
  if (task.owner === 'self' || isMe(task.owner)) return 'You';
  if (task.owner === 'group') return 'Everyone';
  if (!task.owner || task.owner === 'unknown') return 'Owner unclear';
  return task.owner;
}

/**
 * The sentence under an attribution.
 *
 * Only shown where it changes how much the user should trust it. "Pulkit
 * said so" needs no footnote; "we think this was you because yours was the
 * only voice" very much does.
 */
/** A voice nobody has put a name to yet. */
const unnamed = (name: string) => name === 'Someone else' || /^Speaker \d+$/.test(name);

/** Whose words it came from, where that is not simply the owner's. */
function saidNote(task: TaskResponse, isMe: (name: string) => boolean): string | null {
  const by = task.said_by;
  if (!by || by === 'unknown' || by === task.owner) return null;
  if (by === 'self' || isMe(by)) return task.side === 'mine' ? null : 'You said this.';
  return `${unnamed(by) ? 'Someone else' : by} said this.`;
}

function evidenceNote(evidence: OwnerEvidence): string | null {
  switch (evidence) {
    case 'sole_speaker':
      return 'Assumed yours: no one else was speaking in that recording.';
    case 'stated_alone':
      return 'Yours: you said nobody else was there.';
    case 'voice':
      return 'Recognised by voice.';
    case 'unresolved_speaker':
      return 'Somebody said “I will”. The app cannot hear who.';
    default:
      return null;
  }
}

export function TaskCard({
  task,
  expanded,
  onToggleExpand,
  onOpen,
}: {
  task: TaskResponse;
  expanded: boolean;
  onToggleExpand: () => void;
  /** Opens the conversation it came from; absent when already there. */
  onOpen?: () => void;
}) {
  const complete = useCompleteTask();
  const setOwner = useSetTaskOwner();
  const markImportant = useMarkImportant();
  const remove = useRemoveTask();
  const move = useMoveTask();
  const router = useRouter();
  const [picking, setPicking] = useState(false);
  const [dropping, setDropping] = useState(false);
  const [adding, setAdding] = useState(false);
  const [calendarSays, setCalendarSays] = useState<string | null>(null);
  const done = task.status === 'done';
  const note = evidenceNote(task.owner_evidence);
  const asking = !done && (task.side ? task.side === 'unattributed' : task.owner_candidates.length > 0);
  const others = task.owner_candidates.filter((name) => name !== 'you' && name !== 'self' && !unnamed(name));
  const isMe = useIsMe();
  const said = saidNote(task, isMe);
  // Amber for an attribution resting on inference rather than on something
  // the user told us, so a glance distinguishes them.
  const guessed = task.owner_evidence === 'sole_speaker';
  const unknown = !task.owner || task.owner === 'unknown';
  const due = task.due_date
    ? formatDue(task.due_date, task.needs_clarification ? null : task.due_time)
    : task.due_raw
      ? `“${task.due_raw}”`
      : null;
  const dueTone = task.is_overdue
    ? colors.danger
    : task.needs_clarification
      ? colors.warning
      : colors.textDim;
  const slot = done ? null : calendarSlot(task);
  const failed = complete.error ?? setOwner.error ?? markImportant.error ?? remove.error ?? move.error;

  async function addToCalendar() {
    if (!slot || adding) return;
    setAdding(true);
    try {
      setCalendarSays(await addTaskToCalendar(task, slot));
    } finally {
      setAdding(false);
    }
  }

  async function setDate(date: string, time?: string) {
    try {
      const lines = await move.mutateAsync({
        task,
        patch: time ? { due_date: date, due_time: time } : { due_date: date },
      });
      setPicking(false);
      setCalendarSays(lines.join(' ') || null);
    } catch {
      // Shown below from `move.error`.
    }
  }

  return (
    <Animated.View
      layout={LinearTransition.duration(200)}
      style={[
        styles.card,
        task.is_overdue && !done && { borderColor: alpha(colors.danger, 0.45) },
        task.important && !done && { borderColor: alpha(colors.warning, 0.6) },
      ]}
    >
      <View style={styles.top}>
        <Tap
         
          accessibilityRole="checkbox"
          accessibilityState={{ checked: done }}
          accessibilityLabel={done ? `Mark “${task.title}” as not done` : `Mark “${task.title}” as done`}
          onPress={() => complete.mutate({ id: task.id, done: !done })}
          style={styles.checkHit}
        >
          <View style={[styles.check, done && styles.checkDone]}>
            {done ? <Icon name="check" size={18} color={colors.onPastel} /> : null}
          </View>
        </Tap>

        <Tap
         
          accessibilityRole="button"
          accessibilityState={{ expanded }}
          accessibilityLabel={`${task.title}. ${expanded ? 'Hide' : 'Show'} what you can do`}
          onPress={onToggleExpand}
          style={styles.body}
        >
          <Text style={[styles.title, done && styles.struck]}>{task.title}</Text>

          <View style={styles.meta}>
            <View style={styles.metaItem}>
              <Icon name="event" size={15} color={dueTone} />
              <Text style={[styles.metaText, { color: dueTone }]}>
                {task.is_overdue && due
                  ? `Overdue · ${due}`
                  : task.needs_clarification && due
                    ? `${due}, to confirm`
                    : (due ?? 'No deadline')}
              </Text>
            </View>
            {asking ? null : (
            <View style={styles.metaItem}>
              <Icon
                name={unknown ? 'help' : 'person'}
                size={15}
                color={guessed ? colors.warning : colors.textDim}
              />
              <Text style={[styles.metaText, guessed && { color: colors.warning }]}>
                {ownerLabel(task, isMe)}
                {guessed ? ' (assumed)' : ''}
              </Text>
            </View>
            )}
          </View>

          <View style={styles.tags}>
            <ActBadge act={task.act} />
            {task.project ? <Text style={type.tiny}>{task.project}</Text> : null}
            <View style={{ flex: 1 }} />
            <Icon name={expanded ? 'expand_less' : 'expand_more'} size={20} color={colors.textFaint} />
          </View>
        </Tap>

        <Tap
         
          accessibilityRole="button"
          accessibilityState={{ selected: !!task.important }}
          accessibilityLabel={task.important ? 'Unmark important' : 'Mark important'}
          onPress={() => markImportant.mutate({ id: task.id, important: !task.important })}
          style={[styles.star, task.important && { backgroundColor: colors.butter }]}
        >
          <Icon
            name="star"
            size={20}
            color={task.important ? colors.onPastel : colors.textFaint}
          />
        </Tap>
      </View>

      {/* An unresolved speaker is a question, not a dead end. One tap
          settles it with certain evidence, which is worth more than any
          inference the app could have made instead. */}
      {asking ? (
        <View style={styles.ask}>
          <Text style={styles.askText}>
            {said ? `${said} Is it yours to do?` : 'Is this yours to do?'}
          </Text>
          {task.source_quotes[0] ? (
            <Text style={type.dim} numberOfLines={3}>
              “{task.source_quotes[0]}”
            </Text>
          ) : null}
          <View style={styles.askRow}>
            {[
              { owner: 'self', label: 'Yes, mine' },
              ...others.map((name) => ({ owner: name, label: `${name}’s` })),
              { owner: 'Someone else', label: others.length > 0 ? 'Someone else’s' : 'Not mine' },
            ].map((choice) => (
              <Tap
                key={choice.owner}
                accessibilityRole="button"
                accessibilityLabel={choice.label}
                disabled={setOwner.isPending}
                onPress={() => setOwner.mutate({ id: task.id, owner: choice.owner })}
                style={styles.askChip}
              >
                <Text style={styles.askChipText}>{choice.label}</Text>
              </Tap>
            ))}
          </View>
        </View>
      ) : null}

      {failed ? (
        <View style={styles.problem}>
          <ErrorBanner message={String(failed)} />
        </View>
      ) : null}

      {expanded ? (
        <Animated.View entering={FadeIn.duration(220)} style={styles.more}>
          {dropping ? (
            <ConfirmDrop
              question={
                alarmMayRing(task)
                  ? 'Remove this? Its reminder and calendar entry go too. If you set an alarm, turn it off in your clock app.'
                  : 'Remove this? Its reminder and calendar entry go too.'
              }
              yes="Remove"
              busy={remove.isPending}
              onYes={() => remove.mutate(task)}
              onNo={() => setDropping(false)}
            />
          ) : picking ? (
            <DatePrompt
              raw={task.needs_clarification ? task.due_raw : null}
              date={task.due_date && !task.is_overdue ? task.due_date : undefined}
              time={task.due_time ?? undefined}
              busy={move.isPending}
              onCancel={() => setPicking(false)}
              onConfirm={(date, time) => void setDate(date, time)}
            />
          ) : (
            <View style={styles.actions}>
              {slot && !calendarSays ? (
                <Action
                  icon="calendar_month"
                  label={adding ? 'Adding…' : slot.assumed ? 'Add to calendar, 9:00 am' : 'Add to calendar'}
                  onPress={() => void addToCalendar()}
                />
              ) : null}
              {!done ? (
                <Action
                  icon="schedule"
                  label={task.due_date ? 'Change date' : 'Set a date'}
                  // Its own page says what else is on then. A half-said time
                  // is settled here, beside the words it came from.
                  onPress={() =>
                    task.needs_clarification ? setPicking(true) : router.push(`/plan-item?id=${task.id}`)
                  }
                />
              ) : null}
              {/* Wrong either way round is one tap to put right. */}
              {!done && !asking ? (
                <Action
                  icon="person"
                  label={task.side === 'theirs' ? 'This is mine' : 'Not mine'}
                  onPress={() =>
                    setOwner.mutate({ id: task.id, owner: task.side === 'theirs' ? 'self' : 'Someone else' })
                  }
                />
              ) : null}
              <Action icon="delete" label="Remove" onPress={() => setDropping(true)} />
              {onOpen ? (
                <Action icon="arrow_forward" label="See the conversation" onPress={onOpen} />
              ) : null}
            </View>
          )}
          {calendarSays ? (
            <Text accessibilityLiveRegion="polite" style={[type.dim, { marginBottom: space.md }]}>
              {calendarSays}
            </Text>
          ) : null}
          {task.source_quotes.length > 0 ? <Text style={type.label}>Where this came from</Text> : null}
          {task.source_quotes.map((quote, index) => (
            <Quote key={index} text={quote} />
          ))}
          {said && !asking ? <Text style={[type.tiny, { marginTop: space.sm }]}>{said}</Text> : null}
          {note ? (
            <Text style={[type.tiny, { marginTop: space.sm }, guessed && { color: colors.warning }]}>
              {note}
            </Text>
          ) : null}
        </Animated.View>
      ) : null}
    </Animated.View>
  );
}

const styles = themed(() =>
  StyleSheet.create({
    card: {
      backgroundColor: colors.surface,
      borderRadius: radius.lg,
      borderWidth: 1,
      borderColor: 'transparent',
      paddingVertical: space.sm,
      paddingRight: space.sm,
    },
    top: { flexDirection: 'row', alignItems: 'flex-start' },
    checkHit: { width: 52, height: 48, alignItems: 'center', justifyContent: 'center' },
    check: {
      width: 26,
      height: 26,
      borderRadius: 13,
      borderWidth: 2,
      borderColor: colors.textFaint,
      alignItems: 'center',
      justifyContent: 'center',
    },
    checkDone: { backgroundColor: colors.mint, borderColor: colors.mint },
    body: { flex: 1, paddingVertical: space.sm + 2, gap: space.sm },
    title: { fontSize: 16, lineHeight: 22, fontWeight: '600', color: colors.text },
    struck: { textDecorationLine: 'line-through', color: colors.textDim },
    meta: { flexDirection: 'row', flexWrap: 'wrap', columnGap: space.lg, rowGap: space.xs },
    metaItem: { flexDirection: 'row', alignItems: 'center', gap: 6 },
    metaText: { fontSize: 13, lineHeight: 18, color: colors.textDim },
    tags: { flexDirection: 'row', alignItems: 'center', gap: space.sm },
    star: {
      width: 44,
      height: 44,
      borderRadius: 22,
      alignItems: 'center',
      justifyContent: 'center',
      marginTop: 2,
    },

    ask: {
      marginLeft: 52,
      marginRight: space.sm,
      marginBottom: space.sm,
      padding: space.md,
      gap: space.sm,
      borderRadius: radius.md,
      backgroundColor: alpha(colors.warning, 0.12),
    },
    askText: { fontSize: 13, fontWeight: '600', color: colors.text },
    askRow: { flexDirection: 'row', flexWrap: 'wrap', gap: space.sm },
    askChip: {
      minHeight: 44,
      justifyContent: 'center',
      paddingHorizontal: space.lg,
      borderRadius: radius.pill,
      backgroundColor: colors.surface,
      borderWidth: 1,
      borderColor: colors.border,
    },
    askChipText: { fontSize: 14, fontWeight: '600', color: colors.text },

    more: {
      marginLeft: 52,
      marginRight: space.sm,
      marginBottom: space.sm,
      paddingTop: space.md,
      borderTopWidth: 1,
      borderTopColor: colors.border,
    },
    problem: { marginLeft: 52, marginRight: space.sm },
    actions: { flexDirection: 'row', flexWrap: 'wrap', gap: space.sm, marginBottom: space.md },
    action: {
      flexDirection: 'row',
      alignItems: 'center',
      gap: 6,
      minHeight: 44,
      paddingHorizontal: space.md,
      borderRadius: radius.pill,
      backgroundColor: colors.surfaceAlt,
    },
    actionText: { fontSize: 14, fontWeight: '600', color: colors.text },
  }),
);
