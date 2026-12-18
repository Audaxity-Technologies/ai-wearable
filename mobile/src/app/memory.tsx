/**
 * Memory: what the assistant believes, why, and how to correct it.
 *
 * ## Conflicts are surfaced first, then settled by you
 *
 * When two conversations disagree about a deadline, both are kept and shown
 * here - that disagreement is usually the thing most worth knowing. What
 * the app cannot do is work out which is true: that is a fact about the
 * world, and the person who was in the room is the only one who knows.
 *
 * So there are two corrections, and they mean different things:
 *
 * - **This one is right** settles a contradiction. The rivals are closed,
 *   not deleted, so "what did we think last month" still answers.
 * - **Correct** rewrites a fact that was recorded wrongly. It writes a new
 *   version; the original stays readable underneath.
 *
 * Forget remains, and remains destructive. It is the right action for
 * something that should never have been stored at all - not for something
 * merely out of date, which is what the other two are for.
 *
 * ## Nothing is edited in place
 *
 * An app that can silently rewrite its own past is one you cannot check,
 * and checkability is the whole claim this product makes.
 */

import { useState } from 'react';
import {
  Alert,
  Modal,
  Pressable,
  RefreshControl,
  ScrollView,
  StyleSheet,
  TextInput,
  View,
} from 'react-native';
import { Text } from '@/ui/Text';

import {
  useApi,
  useCorrectMemory,
  useMemories,
  useResolveMemoryConflict,
} from '@/api/hooks';
import type { MemoryKind } from '@/api/types';
import {
  Badge,
  Card,
  EmptyState,
  ErrorBanner,
  Loading,
  Quote,
  Row,
  Screen,
} from '@/ui/components';
import { useIsMe } from '@/store/useIsMe';
import { colors, formatDate, formatDay, radius, space, type, themed } from '@/ui/theme';

const FILTERS: { label: string; kind?: MemoryKind; conflicts?: boolean }[] = [
  { label: 'All' },
  { label: 'People', kind: 'person' },
  { label: 'Projects', kind: 'project' },
  { label: 'Facts', kind: 'fact' },
  { label: 'Conflicts', conflicts: true },
];

/** The stored sentence is written for searching ("Arjun committed to: Book
 *  Goa tickets"). Under a title that already says what, say only who. */
function plainly(content: string, name: string, isMe: (who: string) => boolean): string {
  const text = content.replace(/ \(due \d{4}-\d{2}-\d{2}\)/, '');
  const promised = text.match(/^(.+?) committed to: /);
  if (promised) return `${isMe(promised[1]) ? 'You' : promised[1]} promised this.`;
  const asked = text.match(/ — assigned to (.+)$/);
  if (asked) return `${isMe(asked[1]) ? 'You were' : `${asked[1]} was`} asked to do this.`;
  if (text === `Decided: ${name}`) return 'Decided.';
  return text;
}

export default function MemoryScreen() {
  const isMe = useIsMe();
  const [index, setIndex] = useState(0);
  const filter = FILTERS[index];
  const memories = useMemories(filter.kind, filter.conflicts ?? false);
  const api = useApi();
  const resolve = useResolveMemoryConflict();
  const correct = useCorrectMemory();

  //: The row being rewritten, or null. A modal rather than `Alert.prompt`,
  //: which exists only on iOS - on Android it silently does nothing.
  const [editing, setEditing] = useState<
    { id: string; name: string; content: string } | null
  >(null);
  const [draft, setDraft] = useState('');

  function confirmKeep(id: string, name: string) {
    Alert.alert(
      'This version is right?',
      `"${name}" will be the version kept. The ones it contradicts are ` +
        'closed, not deleted - your history still reads correctly.',
      [
        { text: 'Cancel', style: 'cancel' },
        {
          text: "It's right",
          onPress: () => {
            resolve.mutate(id, {
              onError: (error) =>
                Alert.alert('Could not settle it', String(error)),
            });
          },
        },
      ],
    );
  }

  function saveCorrection() {
    if (!editing) return;
    const content = draft.trim();
    if (!content) return;
    correct.mutate(
      { id: editing.id, content },
      {
        onSuccess: () => setEditing(null),
        onError: (error) => Alert.alert('Could not save', String(error)),
      },
    );
  }

  function confirmForget(id: string, name: string) {
    Alert.alert('Forget this?', `"${name}" will be removed from memory.`, [
      { text: 'Cancel', style: 'cancel' },
      {
        text: 'Forget',
        style: 'destructive',
        onPress: async () => {
          await api?.deleteMemory(id);
          void memories.refetch();
        },
      },
    ]);
  }

  return (
    <Screen>
      <ScrollView
        horizontal
        showsHorizontalScrollIndicator={false}
        contentContainerStyle={styles.filters}
      >
        {FILTERS.map((f, i) => (
          <Pressable
            key={f.label}
            onPress={() => setIndex(i)}
            style={[styles.filter, i === index && styles.filterActive]}
          >
            <Text
              style={[
                type.dim,
                i === index && { color: colors.text, fontWeight: '600' },
              ]}
            >
              {f.label}
            </Text>
          </Pressable>
        ))}
      </ScrollView>

      {memories.isLoading ? (
        <Loading />
      ) : (
        <ScrollView
          contentContainerStyle={styles.container}
          refreshControl={
            <RefreshControl
              refreshing={memories.isFetching}
              onRefresh={() => void memories.refetch()}
              tintColor={colors.textDim}
            />
          }
        >
          {memories.isError ? (
            <ErrorBanner message={String(memories.error)} />
          ) : null}

          {(memories.data ?? []).length === 0 ? (
            <EmptyState
              title={
                filter.conflicts ? 'No contradictions' : 'Nothing remembered yet'
              }
              detail={
                filter.conflicts
                  ? 'When a later conversation changes a deadline or an owner, both versions are kept and shown here.'
                  : 'People, projects and commitments build up here as you record.'
              }
            />
          ) : (
            (memories.data ?? []).map((memory) => (
              <Card key={memory.id}>
                <Row style={{ justifyContent: 'space-between' }}>
                  <Badge label={memory.kind} color={colors.accent} />
                  <Row>
                    {memory.has_conflict ? (
                      <Badge label="conflicting" color={colors.danger} />
                    ) : null}
                    {memory.correction ? (
                      <Badge
                        label={
                          memory.correction === 'edited'
                            ? 'you corrected this'
                            : memory.correction === 'kept'
                              ? 'you confirmed this'
                              : 'you rejected this'
                        }
                        color={colors.accent}
                      />
                    ) : null}
                    {memory.is_current === false ? (
                      <Badge label="replaced" color={colors.textFaint} />
                    ) : null}
                    {memory.is_cross_conversation ? (
                      <Badge
                        label={`${memory.mention_count} conversations`}
                        color={colors.success}
                      />
                    ) : null}
                  </Row>
                </Row>

                <Text style={[type.body, { marginTop: space.sm, fontWeight: '600' }]}>
                  {memory.name}
                </Text>
                <Text style={[type.dim, { marginTop: space.xs }]}>
                  {/* The day is on its own line below, said properly. */}
                  {plainly(memory.content, memory.name, isMe)}
                </Text>

                {memory.attributes.due_date ? (
                  <Text style={[type.dim, { marginTop: space.xs }]}>
                    due {formatDay(memory.attributes.due_date)}
                  </Text>
                ) : null}

                {memory.source_quotes.slice(0, 2).map((quote, i) => (
                  <Quote key={i} text={quote} />
                ))}

                <View style={styles.footer}>
                  <Text style={type.tiny}>
                    last heard {formatDate(memory.last_seen)}
                  </Text>
                  <Row style={{ gap: space.lg }}>
                    {memory.has_conflict ? (
                      <Pressable
                        onPress={() => confirmKeep(memory.id, memory.name)}
                      >
                        <Text style={[type.tiny, { color: colors.success }]}>
                          This one&apos;s right
                        </Text>
                      </Pressable>
                    ) : null}
                    <Pressable
                      onPress={() => {
                        setEditing({
                          id: memory.id,
                          name: memory.name,
                          content: memory.content,
                        });
                        setDraft(memory.content);
                      }}
                    >
                      <Text style={[type.tiny, { color: colors.accent }]}>
                        Correct
                      </Text>
                    </Pressable>
                    <Pressable
                      onPress={() => confirmForget(memory.id, memory.name)}
                    >
                      <Text style={[type.tiny, { color: colors.danger }]}>
                        Forget
                      </Text>
                    </Pressable>
                  </Row>
                </View>
              </Card>
            ))
          )}
        </ScrollView>
      )}

      <Modal
        visible={editing !== null}
        animationType="slide"
        transparent
        onRequestClose={() => setEditing(null)}
      >
        <View style={styles.sheetBacking}>
          <View style={styles.sheet}>
            <Text style={type.heading}>Correct this</Text>
            <Text style={[type.tiny, { marginTop: space.xs }]}>
              {editing?.name}
            </Text>
            <TextInput
              value={draft}
              onChangeText={setDraft}
              multiline
              autoFocus
              style={styles.input}
              placeholder="What it should say"
              placeholderTextColor={colors.textFaint}
            />
            {/* Said plainly, because it is the reason this is safe to use. */}
            <Text style={[type.tiny, { marginTop: space.sm }]}>
              The version recorded now stays readable underneath, along with
              what was actually said.
            </Text>
            <Row style={{ justifyContent: 'flex-end', gap: space.lg, marginTop: space.lg }}>
              <Pressable onPress={() => setEditing(null)}>
                <Text style={[type.body, { color: colors.textDim }]}>
                  Cancel
                </Text>
              </Pressable>
              <Pressable
                onPress={saveCorrection}
                disabled={!draft.trim() || correct.isPending}
              >
                <Text
                  style={[
                    type.body,
                    {
                      color: draft.trim() ? colors.accent : colors.textFaint,
                      fontWeight: '600',
                    },
                  ]}
                >
                  {correct.isPending ? 'Saving…' : 'Save'}
                </Text>
              </Pressable>
            </Row>
          </View>
        </View>
      </Modal>
    </Screen>
  );
}

const styles = themed(() => StyleSheet.create({
  container: { padding: space.lg, paddingBottom: space.xxl },
  filters: { gap: space.sm, paddingHorizontal: space.lg, paddingVertical: space.md },
  filter: {
    paddingVertical: space.sm,
    paddingHorizontal: space.lg,
    borderRadius: radius.pill,
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.border,
  },
  filterActive: { backgroundColor: colors.surfaceAlt, borderColor: colors.accent },
  footer: {
    marginTop: space.md,
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
  },
  sheetBacking: {
    flex: 1,
    justifyContent: 'flex-end',
    backgroundColor: 'rgba(0,0,0,0.6)',
  },
  sheet: {
    backgroundColor: colors.surface,
    borderTopLeftRadius: radius.lg,
    borderTopRightRadius: radius.lg,
    borderWidth: 1,
    borderColor: colors.border,
    padding: space.lg,
    paddingBottom: space.xxl,
  },
  input: {
    marginTop: space.md,
    minHeight: 90,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: radius.md,
    backgroundColor: colors.surfaceAlt,
    color: colors.text,
    padding: space.md,
    textAlignVertical: 'top',
  },
}));
