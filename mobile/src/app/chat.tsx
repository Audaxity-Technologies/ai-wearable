/**
 * Chat with your own memory.
 *
 * The difference from the one-shot Recall screen is not that answers are
 * conversational. It is that the SEARCH is: each question narrows what
 * the last one found, so "what did Pulkit commit to last week" can be
 * followed by "what about Manav" without saying "last week" again.
 *
 * ## Why the chips are the most important thing on this screen
 *
 * In conversation people stop restating what they think is shared. By the
 * third follow-up nobody repeats "about Manav, last week" - and if the
 * search is still quietly narrowed to it, an answer that covers a sliver
 * of the week reads as though it covered everything.
 *
 * That is the app inventing scope on the user's behalf. It is the same
 * class of error as inventing a fact and much harder to catch, because
 * every sentence it shows is real.
 *
 * So the active filter is drawn above the composer on every turn, an
 * inherited chip is visibly different from one the user just said, and
 * tapping any chip removes it. They are not decoration; they are the only
 * thing standing between a narrowed search and a user who believes they
 * searched everything.
 */

import { useLocalSearchParams, useRouter } from 'expo-router';
import { useCallback, useRef, useState } from 'react';
import {
  ActivityIndicator,
  KeyboardAvoidingView,
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  TextInput,
  View,
} from 'react-native';
import { Text } from '@/ui/Text';

import { useChat } from '@/api/hooks';
import type { ActiveFilter, ChatTurn } from '@/api/types';
import {
  Badge,
  Button,
  Card,
  EmptyState,
  Quote,
  Row,
  Screen,
} from '@/ui/components';
import { FeedbackRow } from '@/ui/FeedbackRow';
import { colors, radius, space, type, themed } from '@/ui/theme';

const SUGGESTIONS = [
  'what did I promise last week',
  'kal maine kya promise kiya tha?',
  'what was decided yesterday',
  'kal kya karna hai?',
];

/** Shown when the thread arrived from the day ring with a window already
 *  set. None of them names a time: the chip is the time. */
const FRAMED_SUGGESTIONS = [
  'what was going on',
  'did I agree to anything',
  'who was I talking to',
];

export default function ChatScreen() {
  const router = useRouter();
  const chat = useChat();
  const scroller = useRef<React.ComponentRef<typeof ScrollView>>(null);

  /**
   * A window dragged on the day ring, if we arrived from there.
   *
   * Sent with the FIRST question only. After that the thread carries the
   * time range itself - `time` is one of the inherited dimensions - and
   * re-sending it every turn would make it impossible to drop the chip:
   * the user would remove it and the next question would put it straight
   * back.
   */
  const frame = useLocalSearchParams<{
    since?: string;
    until?: string;
    label?: string;
  }>();
  const framed = Boolean(frame.since && frame.until);

  const [threadId, setThreadId] = useState<string | null>(null);
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [draft, setDraft] = useState('');
  const [error, setError] = useState<string | null>(null);

  // The filter in force is whatever the newest assistant turn reported.
  const active =
    [...turns].reverse().find((t) => t.role === 'assistant')?.filters ?? [];

  const send = useCallback(
    async (text: string, options?: { drop?: string[]; reset?: boolean }) => {
      const question = text.trim();
      if (!question) return;
      setError(null);
      setDraft('');
      // Shown immediately: waiting for the server before the question
      // appears makes the app feel like it did not hear you.
      setTurns((prev) => [
        ...prev,
        {
          id: `local-${Date.now()}`,
          role: 'user',
          text: question,
          resolved: null,
          sources: [],
          filters: [],
          clarification: null,
          utterances: [],
          total: 0,
          dropped_citations: [],
        },
      ]);
      try {
        const reply = await chat.mutateAsync({
          text: question,
          thread_id: threadId,
          drop: options?.drop,
          reset: options?.reset,
          // First turn only: see `frame` above.
          ...(threadId === null && framed
            ? {
                since: frame.since,
                until: frame.until,
                time_label: frame.label,
              }
            : null),
        });
        setThreadId(reply.thread_id);
        setTurns((prev) => [...prev, reply.turn]);
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      }
    },
    [chat, threadId, framed, frame.since, frame.until, frame.label],
  );

  /** Removing a chip re-runs the SAME question without that filter. */
  const dropFilter = useCallback(
    (filter: ActiveFilter) => {
      const lastQuestion =
        [...turns].reverse().find((t) => t.role === 'user')?.text ?? '';
      if (lastQuestion) void send(lastQuestion, { drop: [filter.dimension] });
    },
    [turns, send],
  );

  const startOver = useCallback(() => {
    setThreadId(null);
    setTurns([]);
    setError(null);
  }, []);

  return (
    <Screen>
      {/* Without this the keyboard covers the composer and the filter
          chips - which are the two things you need while typing the next
          question. */}
      <KeyboardAvoidingView
        style={{ flex: 1 }}
        behavior={Platform.OS === 'ios' ? 'padding' : 'height'}
      >
      <ScrollView
        ref={scroller}
        contentContainerStyle={styles.feed}
        onContentSizeChange={() =>
          scroller.current?.scrollToEnd({ animated: true })
        }
      >
        {turns.length === 0 ? (
          <EmptyState
            title={
              framed
                ? `Ask about ${frame.label ?? 'that stretch'}`
                : 'Ask about anything you recorded'
            }
            detail={
              framed
                ? 'This thread starts narrowed to the time you picked on the ring. The chip below says so, and you can remove it.'
                : 'Each question narrows the last one, so you can follow up without repeating yourself. Answers only ever come from your own conversations.'
            }
          />
        ) : null}

        {turns.length === 0
          ? (framed ? FRAMED_SUGGESTIONS : SUGGESTIONS).map((suggestion) => (
              <Pressable
                key={suggestion}
                onPress={() => void send(suggestion)}
                style={styles.suggestion}
              >
                <Text style={type.body}>{suggestion}</Text>
              </Pressable>
            ))
          : null}

        {turns.map((turn) =>
          turn.role === 'user' ? (
            <View key={turn.id} style={styles.mine}>
              <Text style={[type.body, { color: colors.onInk }]}>{turn.text}</Text>
            </View>
          ) : (
            <AssistantTurn
              key={turn.id}
              turn={turn}
              onOpen={(sessionId) =>
                router.push(`/conversation/${sessionId}`)
              }
            />
          ),
        )}

        {chat.isPending ? (
          <Row style={{ gap: space.sm, padding: space.md }}>
            <ActivityIndicator color={colors.accent} />
            <Text style={type.dim}>Searching what you recorded…</Text>
          </Row>
        ) : null}

        {error ? (
          <Card style={{ borderColor: colors.danger }}>
            <Text style={[type.body, { color: colors.danger }]}>{error}</Text>
          </Card>
        ) : null}
      </ScrollView>

      {/* The active filter, directly above the composer so it cannot be
          missed while typing the next question. */}
      {active.length > 0 ? (
        <View style={styles.filterBar}>
          <Text style={type.tiny}>
            Searching within — tap to remove
          </Text>
          <Row style={{ gap: space.xs, flexWrap: 'wrap', marginTop: space.xs }}>
            {active.map((filter) => (
              <Pressable
                key={filter.dimension}
                onPress={() => dropFilter(filter)}
              >
                <Badge
                  label={`${filter.label} ×`}
                  color={
                    filter.origin === 'inherited'
                      ? colors.warning
                      : colors.accent
                  }
                />
              </Pressable>
            ))}
            <Pressable onPress={startOver}>
              <Badge label="start over" color={colors.textFaint} />
            </Pressable>
          </Row>
          {active.some((f) => f.origin === 'inherited') ? (
            <Text style={[type.tiny, { marginTop: space.xs }]}>
              Amber filters carried over from an earlier question.
            </Text>
          ) : null}
        </View>
      ) : null}

      <Row style={styles.composer}>
        <TextInput
          value={draft}
          onChangeText={setDraft}
          placeholder="Ask about a person, a day, a place…"
          placeholderTextColor={colors.textFaint}
          onSubmitEditing={() => void send(draft)}
          returnKeyType="send"
          style={styles.input}
          multiline
        />
        <Button
          title={chat.isPending ? '…' : 'Ask'}
          onPress={() => void send(draft)}
          disabled={chat.isPending || !draft.trim()}
        />
      </Row>
      </KeyboardAvoidingView>
    </Screen>
  );
}

function AssistantTurn({
  turn,
  onOpen,
}: {
  turn: ChatTurn;
  onOpen: (sessionId: string) => void;
}) {
  const [showEvidence, setShowEvidence] = useState(false);

  return (
    <Card style={{ marginTop: space.sm }}>
      <Text style={type.body}>{turn.text}</Text>

      {/* A clarification is a question back, not a failure. Answering it
          is one tap. */}
      {turn.clarification?.options?.length ? (
        <Row style={{ gap: space.xs, flexWrap: 'wrap', marginTop: space.sm }}>
          {turn.clarification.options.map((option) => (
            <Badge key={option.value} label={option.label} />
          ))}
        </Row>
      ) : null}

      {turn.total > 0 ? (
        <Pressable
          onPress={() => setShowEvidence((v) => !v)}
          style={{ marginTop: space.sm }}
        >
          <Text style={[type.tiny, { color: colors.accent }]}>
            {showEvidence ? 'Hide' : 'Show'} the {turn.total} sentence
            {turn.total === 1 ? '' : 's'} this came from
          </Text>
        </Pressable>
      ) : null}

      {/* The composed sentence is a convenience. These are the product,
          and every claim stays one tap from the words actually said. */}
      {showEvidence
        ? turn.utterances.map((row, index) => (
            <Pressable
              key={`${row.id}-${index}`}
              onPress={() => row.session_id && onOpen(row.session_id)}
              style={{ marginTop: space.sm }}
            >
              <Quote text={row.text} />
              <Text style={type.tiny}>
                {String(row.started_at ?? '').slice(0, 16).replace('T', ' ')}
                {row.act ? ` · ${row.act}` : ''}
                {row.place_name ? ` · ${row.place_name}` : ''}
              </Text>
            </Pressable>
          ))
        : null}

      {/* A model that cited a source which does not exist is worth saying
          out loud rather than hiding. */}
      {turn.dropped_citations.length > 0 ? (
        <Text style={[type.tiny, { color: colors.warning, marginTop: space.sm }]}>
          {turn.dropped_citations.length} citation
          {turn.dropped_citations.length === 1 ? '' : 's'} pointed at nothing
          and {turn.dropped_citations.length === 1 ? 'was' : 'were'} dropped.
        </Text>
      ) : null}
      {turn.total > 0 ? <FeedbackRow target="answer" /> : null}
    </Card>
  );
}

const styles = themed(() => StyleSheet.create({
  feed: { padding: space.lg, gap: space.sm, paddingBottom: space.xl },
  mine: {
    alignSelf: 'flex-end',
    maxWidth: '85%',
    backgroundColor: colors.ink,
    borderRadius: radius.lg,
    paddingVertical: space.sm,
    paddingHorizontal: space.md,
    marginTop: space.sm,
  },
  suggestion: {
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: radius.sm,
    padding: space.md,
  },
  filterBar: {
    paddingHorizontal: space.lg,
    paddingTop: space.sm,
    borderTopWidth: 1,
    borderTopColor: colors.border,
  },
  composer: {
    padding: space.lg,
    gap: space.sm,
    alignItems: 'flex-end',
  },
  input: {
    flex: 1,
    maxHeight: 120,
    color: colors.text,
    fontSize: 15,
    paddingVertical: space.sm,
    paddingHorizontal: space.md,
    borderRadius: radius.sm,
    backgroundColor: colors.surfaceAlt,
  },
}));
