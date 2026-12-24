/**
 * One conversation: summary, extracted items, transcript.
 *
 * Every extracted item shows its speech act, its owner and the words it came
 * from. If the AI got something wrong, you can see exactly where it got it.
 */

import { useQueryClient } from '@tanstack/react-query';
import { useLocalSearchParams, useRouter } from 'expo-router';
import { useState } from 'react';
import { Alert, ScrollView, StyleSheet, View } from 'react-native';
import { Text } from '@/ui/Text';

import { useLock } from '@/store/lock';
import {
  useApi,
  useAnalysis,
  useDeleteSession,
  useReanalyze,
  useReceipt,
  useSession,
  useSessionUtterances,
  useTasks,
  useTranscript,
} from '@/api/hooks';
import {
  ActBadge,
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
import { placeName } from '@/api/types';
import { phone } from '@/../modules/phone-actions';
import {
  canSharePdf,
  canShareText,
  copyNotes,
  sharePdf,
  shareText,
  type NoteLine,
  type SharedNotes,
} from '@/actions/shareNotes';
import { ConversationAssistant } from '@/ui/ConversationAssistant';
import { Icon } from '@/ui/Icon';
import { Tap } from '@/ui/motion';
import { NotesCard } from '@/ui/NotesCard';
import { ParticipantsCard } from '@/ui/ParticipantsCard';
import { ReceiptCard } from '@/ui/ReceiptCard';
import { TaskCard } from '@/ui/TaskCard';
import { UtteranceTimeline } from '@/ui/UtteranceTimeline';
import {
  colors,
  formatDate,
  formatDue,
  formatDuration,
  formatTime,
  space,
  statusLabel,
  type,
  themed
} from '@/ui/theme';
import { useIsMe } from '@/store/useIsMe';

/** What the server turns into tasks; everything else is only read. */
const ACTIONABLE = ['commitment', 'assignment', 'requirement'];

export default function ConversationScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const sessionId = String(id ?? '');
  const router = useRouter();

  const session = useSession(sessionId);
  const isMe = useIsMe();
  // `self` is the account holder, whatever their name is.
  const mine = (owner: string) => owner === 'self' || isMe(owner);
  const analysis = useAnalysis(sessionId, session.data?.status);
  const transcript = useTranscript(sessionId);
  const receipt = useReceipt(sessionId);
  const utterances = useSessionUtterances(sessionId);
  const remove = useDeleteSession();
  const reanalyze = useReanalyze();
  const [showTranscript, setShowTranscript] = useState(false);
  const [copied, setCopied] = useState(false);
  const tasks = useTasks();
  const [openTask, setOpenTask] = useState<string | null>(null);
  const api = useApi();
  const queries = useQueryClient();
  const lockOn = useLock((s) => s.on);
  const [hiding, setHiding] = useState(false);
  const [hideProblem, setHideProblem] = useState<string | null>(null);

  if (session.isLoading) return <Loading />;
  if (session.isError) {
    return (
      <Screen>
        <ScrollView contentContainerStyle={styles.container}>
          <ErrorBanner
            message={
              /not found/i.test(String(session.error))
                ? 'This conversation is not here. It was deleted, or made private. Private ones are in Settings, under Privacy lock.'
                : String(session.error)
            }
          />
        </ScrollView>
      </Screen>
    );
  }

  const data = session.data!;
  const settled = data.status === 'ready' || data.status === 'failed';
  const notes = analysis.data?.notes ?? [];
  const learning = analysis.data?.kind === 'learning';
  // What this conversation asked of someone, as live tasks to act on. The
  // rest (decisions, questions, ideas) is only read. An item that became a
  // task is matched by the words it came from: its title can differ once
  // merged with an earlier mention. Removed tasks stay hidden here too.
  const ours = (tasks.data ?? []).filter((t) => t.source_session_ids.includes(sessionId));
  const reminders = ours.filter((t) => t.status !== 'cancelled');
  const items = analysis.data?.items ?? [];
  const readOnly = items.filter(
    (item) =>
      !ACTIONABLE.includes(item.act) ||
      !ours.some((t) => t.source_quotes.includes(item.source_quote)),
  );
  const writing = data.status === 'analyzing' || reanalyze.isPending;

  function confirmDelete() {
    Alert.alert(
      'Delete this conversation?',
      'The audio, transcript and anything derived only from it are removed. This cannot be undone.',
      [
        { text: 'Cancel', style: 'cancel' },
        {
          text: 'Delete',
          style: 'destructive',
          onPress: async () => {
            await remove.mutateAsync(sessionId);
            router.back();
          },
        },
      ],
    );
  }

  async function togglePrivate() {
    // Hiding something behind a lock that is off hides nothing.
    if (!lockOn) return router.push('/privacy');
    setHiding(true);
    setHideProblem(null);
    try {
      await api!.setPrivate(sessionId, !data.private);
      if (router.canGoBack()) router.back();
      else router.replace('/');
      // Everything drawn from it changes, wherever it is on screen.
      queries.removeQueries({ queryKey: ['session', sessionId] });
      void queries.invalidateQueries();
    } catch (error) {
      setHideProblem(String(error));
    } finally {
      setHiding(false);
    }
  }

  /** The notes to send to somebody, as a PDF or as text. */
  function sharedNotes(): SharedNotes {
    const a = analysis.data;
    const lines: NoteLine[] = [
      { kind: 'small', text: `${formatDate(data.started_at)} · ${formatTime(data.started_at)}` },
    ];
    if (a?.summary) lines.push({ kind: 'text', text: a.summary });
    for (const note of a?.notes ?? []) {
      lines.push({ kind: 'heading', text: note.heading });
      for (const point of note.points) lines.push({ kind: 'point', text: point });
    }
    if (a && a.items.length > 0) lines.push({ kind: 'heading', text: 'To do and decisions' });
    for (const item of a?.items ?? []) {
      const owner =
        item.owner === 'unknown' || item.owner === 'group'
          ? ''
          : mine(item.owner)
            ? ' (me)'
            : ` (${item.owner})`;
      const due = item.due.date ? ` · due ${formatDue(item.due.date, item.due.time)}` : '';
      lines.push({ kind: 'point', text: `${item.title}${owner}${due}` });
    }
    return { title: a?.title || data.title || 'Conversation', lines };
  }

  async function share(send: (notes: SharedNotes) => Promise<void>) {
    try {
      await send(sharedNotes());
    } catch (error) {
      Alert.alert('Could not share the notes', String(error).replace(/^Error: /, ''));
    }
  }

  return (
    <Screen>
      <ScrollView contentContainerStyle={styles.container}>
        <Card>
          <Row style={{ justifyContent: 'space-between' }}>
            <Text style={type.dim}>
              {formatDate(data.started_at)} · {formatTime(data.started_at)}
            </Text>
            <Badge
              label={statusLabel(data.status)}
              color={
                data.status === 'ready'
                  ? colors.success
                  : data.status === 'failed'
                    ? colors.danger
                    : colors.accent
              }
            />
          </Row>
          <Text style={[type.title, { marginTop: space.sm, fontSize: 20 }]}>
            {analysis.data?.title || data.title || 'Untitled conversation'}
          </Text>
          <Row style={{ marginTop: space.xs, gap: space.sm }}>
            <Text style={type.dim}>{formatDuration(data.duration_s)}</Text>
            {data.private ? <Badge label="Private" color={colors.mint} /> : null}
            {learning ? <Badge label="Lecture or talk" color={colors.accent} /> : null}
            {analysis.data?.kind === 'meeting' ? <Badge label="Meeting" /> : null}
          </Row>

          {/* Names only. Coordinates are an index, not an answer - nobody
              asks what they said at 28.524, 77.186. */}
          {data.places && data.places.length > 0 ? (
            <Text style={[type.dim, { marginTop: space.xs }]}>
              {data.places.map((entry) => placeName(entry.place)).join(' · ')}
            </Text>
          ) : null}

          {!settled ? (
            <Text style={[type.dim, { marginTop: space.md }]}>
              Still processing — this updates on its own.
            </Text>
          ) : null}

          {data.status === 'failed' ? (
            <Text style={[type.dim, { marginTop: space.md, color: colors.danger }]}>
              Failed at {data.failed_stage}: {data.error}
            </Text>
          ) : null}
        </Card>

        {/* A lecture or video has no one to name; asking would only push
            the notes down. */}
        {learning ? null : (
          <ParticipantsCard
            sessionId={sessionId}
            participants={data.participants ?? []}
            heard={(analysis.data?.participants ?? []).filter((p) => p.speaking).map((p) => p.name)}
          />
        )}

        {/* Placed above the summary deliberately: whether to believe the
            analysis is prior to reading it. */}
        {receipt.data ? <ReceiptCard receipt={receipt.data} /> : null}

        {writing ? (
          <Card>
            <Row style={{ gap: space.sm }}>
              <Icon name="hourglass_top" size={18} color={colors.textDim} />
              <Text style={type.body}>Writing the summary and notes… this updates on its own.</Text>
            </Row>
          </Card>
        ) : analysis.data?.degraded ? (
          <Card>
            <Row style={{ gap: space.sm, alignItems: 'flex-start' }}>
              <Icon name="cloud_off" size={20} color={colors.warning} />
              <View style={{ flex: 1 }}>
                <Text style={[type.body, { fontWeight: '600' }]}>No summary yet</Text>
                <Text style={[type.dim, { marginTop: space.xs }]}>
                  {busyReason(analysis.data.degraded_reason)} The transcript is safe; nothing
                  was lost. Audaxity tries again on its own every hour, or you can now.
                </Text>
              </View>
            </Row>
            <Button
              title="Try again"
              onPress={() => reanalyze.mutate(sessionId)}
              loading={reanalyze.isPending}
              style={{ marginTop: space.md }}
            />
            {reanalyze.isError ? (
              <Text style={[type.tiny, { marginTop: space.sm, color: colors.danger }]}>
                Could not ask the server. Check your connection and try again.
              </Text>
            ) : null}
          </Card>
        ) : null}

        {analysis.data?.summary ? (
          <Card>
            <Text style={type.heading}>Summary</Text>
            <Text style={[type.body, { marginTop: space.sm }]}>
              {analysis.data.summary}
            </Text>
            {analysis.data.participants.length > 0 ? (
              <Row style={{ marginTop: space.md, flexWrap: 'wrap' }}>
                {analysis.data.participants.map((p) => (
                  <Badge
                    key={p.name}
                    label={p.speaking ? p.name : `${p.name} (mentioned)`}
                  />
                ))}
              </Row>
            ) : null}
            {analysis.data.projects.length > 0 ? (
              <Row style={{ marginTop: space.sm, flexWrap: 'wrap' }}>
                {analysis.data.projects.map((project) => (
                  <Badge key={project} label={project} color={colors.accent} />
                ))}
              </Row>
            ) : null}
          </Card>
        ) : null}

        {/* Above the notes: what you owe is what you came back for. */}
        {reminders.length > 0 ? (
          <View style={{ gap: space.sm, marginBottom: space.md }}>
            <Text style={[type.heading, styles.sectionHeading]}>Reminders</Text>
            {reminders.map((task) => (
              <TaskCard
                key={task.id}
                task={task}
                expanded={openTask === task.id}
                onToggleExpand={() => setOpenTask(openTask === task.id ? null : task.id)}
              />
            ))}
          </View>
        ) : null}

        {notes.length > 0 ? <NotesCard notes={notes} learning={learning} /> : null}

        {analysis.data?.summary || (analysis.data && analysis.data.items.length > 0) ? (
          <Row style={{ gap: space.sm }}>
            {canSharePdf ? (
              <Button
                title="Share PDF"
                variant="secondary"
                onPress={() => void share(sharePdf)}
                style={{ flex: 1 }}
              />
            ) : null}
            {canShareText(sharedNotes()) ? (
              <Button
                title={canSharePdf ? 'Share text' : 'Share notes'}
                variant="secondary"
                onPress={() => void share(shareText)}
                style={{ flex: 1 }}
              />
            ) : null}
            {phone?.copyText ? (
              <Button
                title={copied ? 'Copied' : 'Copy'}
                variant="secondary"
                onPress={() => setCopied(copyNotes(sharedNotes()))}
                style={{ flex: 1 }}
              />
            ) : null}
          </Row>
        ) : null}

        {data.status === 'ready' && transcript.data?.transcript ? (
          <ConversationAssistant sessionId={sessionId} />
        ) : null}

        {readOnly.length > 0 ? (
          <>
            <Text style={[type.heading, styles.sectionHeading]}>
              {reminders.length > 0 ? 'Decisions and more' : 'Commitments and decisions'}
            </Text>
            {readOnly.map((item, index) => (
              <Card key={`${item.title}-${index}`}>
                <Row style={{ justifyContent: 'space-between' }}>
                  <ActBadge act={item.act} />
                  {item.due.resolution === 'ambiguous' ? (
                    <Badge label="date unclear" color={colors.warning} />
                  ) : null}
                </Row>
                <Text style={[type.body, { marginTop: space.sm, fontWeight: '600' }]}>
                  {item.title}
                </Text>
                <Text style={[type.dim, { marginTop: space.xs }]}>
                  {item.owner === 'unknown'
                    ? 'Nobody clearly took this on'
                    : item.owner === 'group'
                      ? 'Agreed between the speakers'
                      : mine(item.owner)
                        ? 'You'
                        : item.owner}
                  {item.due.date
                    ? ` · due ${formatDue(item.due.date, item.due.resolution === 'ambiguous' ? null : item.due.time)}`
                    : item.due.raw
                      ? ` · “${item.due.raw}”`
                      : ''}
                </Text>
                <Quote text={item.source_quote} />
              </Card>
            ))}
          </>
        ) : settled &&
          analysis.isFetched &&
          !analysis.data?.degraded &&
          items.length === 0 &&
          notes.length === 0 ? (
          <EmptyState
            icon="notes"
            title="Nothing worth remembering"
            detail="No commitments or decisions were found in this conversation."
          />
        ) : null}

        {transcript.data?.transcript ? (
          <>
            <Tap
              onPress={() => setShowTranscript((v) => !v)}
              style={styles.toggle}
              accessibilityLabel={showTranscript ? 'Hide the transcript' : 'Show the transcript'}
            >
              <Text style={type.heading}>Transcript</Text>
              <Icon
                name={showTranscript ? 'expand_less' : 'expand_more'}
                size={22}
                color={colors.textDim}
              />
            </Tap>
            {showTranscript ? (
              <Card>
                {transcript.data.segments.map((segment) => (
                  <View key={segment.segment_id} style={{ marginBottom: space.md }}>
                    <Text style={type.tiny}>
                      segment {segment.seq + 1} ·{' '}
                      {formatDuration(segment.duration_s)}
                    </Text>
                    <Text style={[type.body, { marginTop: space.xs }]}>
                      {segment.text ?? '(no speech detected)'}
                    </Text>
                  </View>
                ))}
              </Card>
            ) : null}
          </>
        ) : null}

        {utterances.data ? (
          <UtteranceTimeline
            utterances={utterances.data.utterances}
            sessionId={sessionId}
            here={(data.participants ?? []).map((p) => p.person_id)}
          />
        ) : null}

        <Button
          title={data.private ? 'Stop keeping this private' : 'Make private'}
          variant="secondary"
          onPress={() => void togglePrivate()}
          loading={hiding}
          style={{ marginTop: space.lg }}
        />
        <Text style={[type.tiny, { marginTop: space.sm, textAlign: 'center' }]}>
          {data.private
            ? 'It would be found in search, answers and tasks again.'
            : 'Leaves it out of search, answers, tasks and Live. You find it under Settings, Privacy lock.'}
        </Text>
        {hideProblem ? <ErrorBanner message={hideProblem} /> : null}

        <Button
          title="Delete this conversation"
          variant="danger"
          onPress={confirmDelete}
          loading={remove.isPending}
          style={{ marginTop: space.lg }}
        />
        <Text style={[type.tiny, { marginTop: space.sm, textAlign: 'center' }]}>
          Removes the audio, transcript, and memories only this conversation
          supports.
        </Text>
      </ScrollView>
    </Screen>
  );
}

const styles = themed(() => StyleSheet.create({
  container: { padding: space.lg, paddingBottom: space.xxl },
  sectionHeading: { marginTop: space.lg, marginBottom: space.sm },
  toggle: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    minHeight: 48,
    marginTop: space.md,
  },
}));

/** Why the summary could not be made, in words a person can act on. */
function busyReason(reason: string | null): string {
  const r = (reason ?? '').toLowerCase();
  if (r.includes('503') || r.includes('high demand') || r.includes('429') || r.includes('rate'))
    return 'The AI service was overloaded when this recording finished.';
  if (r.includes('timed out') || r.includes('timeout'))
    return 'The AI service took too long on this recording.';
  if (r.includes('too short')) return 'There was too little speech to summarise.';
  return 'The summary could not be written this time.';
}
