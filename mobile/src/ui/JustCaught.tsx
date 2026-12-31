/**
 * Straight after a talk: what it caught, and the next step.
 *
 * The first-day win (docs/STAGES.md, Stage 1). While the recording is still
 * being processed, it says so; once ready it says in one line what was
 * found - promises, decisions, notes - and offers the one thing worth doing
 * next: open it, or review the follow-up drafted for it.
 */

import { useRouter } from 'expo-router';
import { StyleSheet, View } from 'react-native';

import { useAnalysis, usePendingActions, useSession } from '@/api/hooks';
import { addDays } from '@/actions/when';
import { firstClash, spanSaid, timeSaid } from '@/plan/plan';
import { usePlan } from '@/plan/usePlan';
import { Button } from './components';
import { Icon } from './Icon';
import { Text } from './Text';
import { alpha, colors, radius, space, themed, type } from './theme';

function plural(count: number, one: string, many: string): string {
  return `${count} ${count === 1 ? one : many}`;
}

export function JustCaught({ sessionId }: { sessionId: string }) {
  const router = useRouter();
  const session = useSession(sessionId);
  const status = session.data?.status;
  const analysis = useAnalysis(sessionId, status);
  const pending = usePendingActions();
  const done = status === 'ready' || status === 'analyzed';
  const failed = status === 'failed';
  const data = analysis.data;

  const promises =
    data?.items.filter((item) => item.act === 'commitment' || item.act === 'assignment').length ?? 0;
  const decisions = data?.items.filter((item) => item.act === 'decision').length ?? 0;
  const notes = data?.notes?.length ?? 0;
  const found = [
    promises ? plural(promises, 'thing to do', 'things to do') : null,
    decisions ? plural(decisions, 'decision', 'decisions') : null,
    notes ? plural(notes, 'topic of notes', 'topics of notes') : null,
  ].filter(Boolean);
  const waiting = (pending.data?.actions ?? []).filter(
    (action) => action.source_session_id === sessionId,
  );
  const followUps = waiting.length;
  // Two weeks: what a talk plans is nearly always closer than that.
  const timed = waiting.some((action) => action.payload.time);
  const plan = usePlan(addDays(0), 14, timed);
  const clash = timed ? firstClash(waiting, plan.entries) : null;

  let title = 'Processing your conversation';
  let detail = 'Transcribing, then finding tasks, promises and notes.';
  if (failed) {
    title = 'This one could not be processed';
    detail = 'Open it to see what happened. Nothing you recorded was deleted.';
  } else if (done && data?.degraded) {
    title = 'Transcript ready, summary still coming';
    detail = 'The summary failed for now. Audaxity tries again on its own every hour.';
  } else if (done && data) {
    title = data.title || 'Your conversation is ready';
    detail = found.length
      ? `Caught ${found.join(', ').replace(/, ([^,]*)$/, ' and $1')}.`
      : 'Summary and transcript are ready. Nothing to follow up.';
  }

  return (
    <View style={styles.card}>
      <View style={styles.head}>
        <Icon name={done ? 'task_alt' : failed ? 'error' : 'hourglass_top'} size={20} color={colors.onPastel} />
        <Text style={styles.title} numberOfLines={2}>
          {title}
        </Text>
      </View>
      <Text style={[type.dim, { color: alpha(colors.onPastel, 0.75) }]}>{detail}</Text>
      {done && clash ? (
        <View style={styles.clash}>
          <Icon name="event_busy" size={18} color={colors.onPastel} />
          <Text style={styles.clashText}>
            “{clash.action.title}” overlaps “{clash.other.title}”,{' '}
            {clash.other.guessed ? timeSaid(clash.other.start) : spanSaid(clash.other)}. Nothing is set yet.
          </Text>
        </View>
      ) : null}
      {done && followUps > 0 ? (
        <Button
          title={followUps === 1 ? 'Review the follow-up' : `Review ${followUps} follow-ups`}
          onPress={() => router.push('/approvals')}
          style={{ marginTop: space.sm }}
        />
      ) : null}
      <Button
        title={done ? 'See what it caught' : 'Open it'}
        variant={done && followUps > 0 ? 'ghost' : 'primary'}
        onPress={() => router.push(`/conversation/${sessionId}`)}
        style={{ marginTop: space.sm }}
      />
    </View>
  );
}

const styles = themed(() =>
  StyleSheet.create({
    card: { backgroundColor: colors.sky, borderRadius: radius.lg, padding: space.lg, gap: space.xs },
    head: { flexDirection: 'row', alignItems: 'center', gap: space.sm },
    clash: { flexDirection: 'row', gap: space.sm, marginTop: space.xs },
    clashText: { flex: 1, color: colors.onPastel, fontSize: 14, lineHeight: 20, fontWeight: '600' },
    title: { flex: 1, color: colors.onPastel, fontSize: 17, fontWeight: '600' },
  }),
);
