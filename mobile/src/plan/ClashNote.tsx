/**
 * "You already have something then."
 *
 * Said, never enforced: people do mean to be in two places, or to leave one
 * early. It offers other times for either thing and changes nothing until
 * one is tapped. When another person is part of it, moving is not up to one
 * side, so it can also write them a message, which waits in Approvals.
 */

import { StyleSheet, View } from 'react-native';

import { Icon } from '@/ui/Icon';
import { Tap } from '@/ui/motion';
import { Text } from '@/ui/Text';
import { alpha, colors, radius, space, themed, type } from '@/ui/theme';
import { otherTimes, spanSaid, whenSaid, type PlanEntry } from './plan';

function Times({
  label,
  times,
  near,
  busy,
  onPick,
}: {
  label: string;
  times: number[];
  near: number;
  busy?: boolean;
  onPick: (at: number) => void;
}) {
  if (times.length === 0) return null;
  return (
    <View style={{ gap: space.xs }}>
      <Text style={type.dim}>{label}</Text>
      <View style={styles.times}>
        {times.map((at) => (
          <Tap
            key={at}
            accessibilityRole="button"
            accessibilityLabel={`${label} ${whenSaid(at, near)}`}
            disabled={busy}
            onPress={() => onPick(at)}
            style={[styles.time, busy ? { opacity: 0.45 } : null]}
          >
            <Text style={styles.timeText}>{whenSaid(at, near)}</Text>
          </Tap>
        ))}
      </View>
    </View>
  );
}

function AskThem({ label, busy, onPress }: { label: string; busy?: boolean; onPress: () => void }) {
  return (
    <Tap
      accessibilityRole="button"
      accessibilityLabel={label}
      disabled={busy}
      onPress={onPress}
      style={[styles.ask, busy ? { opacity: 0.45 } : null]}
    >
      <Icon name="chat" size={17} color={colors.accent} />
      <Text style={styles.askText}>{label}</Text>
    </Tap>
  );
}

/** Said in a conversation, so there is probably somebody to ask. */
const fromATalk = (entry: PlanEntry) =>
  !!entry.task && !entry.task.by_hand && entry.task.source_session_ids.length > 0;

export function ClashNote({
  wanted,
  clashes,
  entries,
  busy,
  onMove,
  onMoveOther,
  onAsk,
  onAskOther,
  drafted,
  onOpenDraft,
}: {
  wanted: { start: number; end: number; guessed: boolean; key?: string };
  clashes: PlanEntry[];
  /** Everything on, for finding somewhere else. */
  entries: PlanEntry[];
  busy?: boolean;
  onMove: (at: number) => void;
  onMoveOther?: (entry: PlanEntry, at: number) => void;
  /** Write a message suggesting these times. Left out when nobody else is
   *  part of it. */
  onAsk?: (times: number[]) => void;
  onAskOther?: (entry: PlanEntry, times: number[]) => void;
  /** The message, once written. */
  drafted?: string | null;
  onOpenDraft?: () => void;
}) {
  if (clashes.length === 0) return null;
  const only = clashes.length === 1 ? clashes[0] : null;
  const other = only?.task && onMoveOther ? only : null;
  const elsewhere = only && only.kind === 'event';
  const self: PlanEntry = {
    ...wanted, key: wanted.key ?? 'wanted', title: '', kind: 'task', free: false, inCalendar: false,
  };

  const times = otherTimes(wanted, entries, { except: wanted.key });
  const timesForOther = other
    ? otherTimes(other, [...entries.filter((e) => e.key !== self.key), self], { except: other.key })
    : [];

  return (
    <View accessibilityLiveRegion="polite" style={styles.note}>
      <View style={styles.head}>
        <Icon name="event_busy" size={18} color={colors.warning} />
        <View style={{ flex: 1, gap: 2 }}>
          <Text style={styles.title}>
            {only ? `This overlaps “${only.title}”` : `This overlaps ${clashes.length} things`}
          </Text>
          {clashes.slice(0, 3).map((e) => (
            <Text key={e.key} style={type.dim}>
              {only ? spanSaid(e) : `${e.title}, ${spanSaid(e)}`}
            </Text>
          ))}
          {wanted.guessed || clashes.some((e) => e.guessed) ? (
            <Text style={type.dim}>Nobody said how long, so an hour is a guess.</Text>
          ) : null}
        </View>
      </View>
      <Times
        label="Move this to"
        times={times}
        near={wanted.start}
        busy={busy}
        onPick={onMove}
      />
      {onAsk && times.length > 0 ? (
        <AskThem label="Write a message asking to move this" busy={busy} onPress={() => onAsk(times)} />
      ) : null}
      {other ? (
        <>
          <Times
            label={`Or move “${other.title}” to`}
            times={timesForOther}
            near={other.start}
            busy={busy}
            onPick={(at) => onMoveOther!(other, at)}
          />
          {onAskOther && fromATalk(other) && timesForOther.length > 0 ? (
            <AskThem
              label={`Write a message asking to move “${other.title}”`}
              busy={busy}
              onPress={() => onAskOther(other, timesForOther)}
            />
          ) : null}
        </>
      ) : elsewhere ? (
        <Text style={type.dim}>“{only.title}” is in your calendar. To move that one, change it there.</Text>
      ) : null}
      {drafted ? (
        <View style={styles.draft}>
          <Text style={type.body}>{drafted}</Text>
          <Text style={type.dim}>This waits in Approvals for you to change and send. Nothing has moved.</Text>
          {onOpenDraft ? <AskThem label="Open Approvals" onPress={onOpenDraft} /> : null}
        </View>
      ) : null}
    </View>
  );
}

const styles = themed(() =>
  StyleSheet.create({
    note: {
      marginTop: space.md,
      padding: space.md,
      gap: space.md,
      borderRadius: radius.md,
      backgroundColor: alpha(colors.warning, 0.12),
    },
    head: { flexDirection: 'row', gap: space.sm },
    title: { fontSize: 14, lineHeight: 19, fontWeight: '600', color: colors.text },
    times: { flexDirection: 'row', flexWrap: 'wrap', gap: space.sm },
    time: {
      minHeight: 44,
      justifyContent: 'center',
      paddingHorizontal: space.lg,
      borderRadius: radius.pill,
      backgroundColor: colors.surface,
      borderWidth: 1,
      borderColor: colors.border,
    },
    ask: { flexDirection: 'row', alignItems: 'center', gap: space.sm, minHeight: 44 },
    askText: { flexShrink: 1, fontSize: 14, lineHeight: 19, fontWeight: '600', color: colors.accent },
    draft: { gap: space.xs, padding: space.md, borderRadius: radius.md, backgroundColor: colors.surface },
    timeText: { fontSize: 14, fontWeight: '600', color: colors.text },
  }),
);
