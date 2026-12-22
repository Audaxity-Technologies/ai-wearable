/**
 * The conversation, sentence by sentence.
 *
 * The transcript view shows one block of text. This shows the grain the
 * product actually reasons about: each sentence with its own timestamp, its
 * place, and the speech act of any item extracted from it.
 *
 * ## Why it is worth a screen
 *
 * It is the only place a user can see **why** an item was extracted, and
 * check it. A commitment card says "send the compliance forms"; this says
 * which sentence that came from, at what time, and that the model read it as
 * a commitment rather than a suggestion. When the extraction is wrong, this
 * is where that becomes visible instead of mysterious.
 *
 * Unlinked sentences are shown too, and shown plainly. Most speech is not a
 * commitment, and hiding the ordinary parts would make the extraction look
 * more certain than it is.
 *
 * Each line shows who said it when the voice was recognised. Tapping a line
 * lets the user say who it was: the label is kept, and while the recording
 * is still held their voice is learned, so the next conversation knows them.
 */

import { useState } from 'react';
import { Alert, View } from 'react-native';
import { Text } from './Text';

import { usePeople, useSetSpeaker } from '../api/hooks';
import type { UtteranceRow } from '../api/types';
import { ActBadge, Badge, Button, Card, Row } from './components';
import { Tap } from './motion';
import { colors, radius, space, type } from './theme';

/** Most-mentioned people first; a long contact list helps nobody here. */
const PICK_LIMIT = 8;

function SpeakerPicker({
  row,
  sessionId,
  onDone,
}: {
  row: UtteranceRow;
  sessionId: string;
  onDone: () => void;
}) {
  const people = usePeople();
  const set = useSetSpeaker(sessionId);
  const choices = (people.data?.people ?? [])
    .filter((p) => !p.is_self)
    .sort((a, b) => b.mention_count - a.mention_count)
    .slice(0, PICK_LIMIT);

  async function pick(who: { person_id?: string; me?: boolean }, name: string) {
    try {
      const result = await set.mutateAsync({ id: row.id, who });
      onDone();
      Alert.alert(
        result.learned ? `Learned ${name === 'You' ? 'your' : `${name}'s`} voice` : 'Saved',
        result.learned
          ? 'Lines in that voice will be recognised from now on.'
          : result.detail || 'The line is labelled.',
      );
    } catch (error) {
      Alert.alert('Could not save', String(error));
    }
  }

  return (
    <View style={{ marginTop: space.sm }}>
      <Text style={type.tiny}>Who said this?</Text>
      <Row style={{ flexWrap: 'wrap', gap: space.xs, marginTop: space.xs }}>
        <Chip label="Me" onPress={() => void pick({ me: true }, 'You')} />
        {choices.map((p) => (
          <Chip
            key={p.id}
            label={p.canonical_name}
            onPress={() => void pick({ person_id: p.id }, p.canonical_name)}
          />
        ))}
        <Chip label="Cancel" dim onPress={onDone} />
      </Row>
      {choices.length === 0 ? (
        <Text style={[type.tiny, { marginTop: space.xs }]}>
          People appear here once they are named in a conversation.
        </Text>
      ) : null}
    </View>
  );
}

function Chip({ label, onPress, dim }: { label: string; onPress: () => void; dim?: boolean }) {
  return (
    <Tap
      accessibilityRole="button"
      accessibilityLabel={label}
      onPress={onPress}
      style={{
        paddingHorizontal: space.md,
        paddingVertical: space.xs,
        borderRadius: radius.md,
        backgroundColor: dim ? 'transparent' : colors.surfaceAlt,
      }}
    >
      <Text style={[type.dim, { color: dim ? colors.textDim : colors.text }]}>{label}</Text>
    </Tap>
  );
}

const COLLAPSED = 8;

function clock(iso: string): string {
  return new Date(iso).toLocaleTimeString('en-IN', {
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  });
}

export function UtteranceTimeline({
  utterances,
  sessionId,
}: {
  utterances: UtteranceRow[];
  sessionId: string;
}) {
  const [expanded, setExpanded] = useState(false);
  const [picking, setPicking] = useState<string | null>(null);
  if (utterances.length === 0) return null;

  const shown = expanded ? utterances : utterances.slice(0, COLLAPSED);
  const linked = utterances.filter((row) => row.act !== null).length;
  const placed = utterances.filter((row) => row.place_name).length;

  return (
    <Card>
      <Row style={{ justifyContent: 'space-between' }}>
        <Text style={type.heading}>Sentence by sentence</Text>
        <Badge label={`${utterances.length}`} />
      </Row>
      <Text style={[type.dim, { marginTop: space.xs }]}>
        {linked} carried something worth keeping
        {placed > 0 ? ` · ${placed} know where you were` : ''}
      </Text>

      {shown.map((row) => (
        <Tap
          key={row.id}
          accessibilityLabel={`Line: ${row.text}. Tap to say who said it.`}
          onPress={() => setPicking(picking === row.id ? null : row.id)}
          style={{
            paddingVertical: space.sm,
            borderTopWidth: 1,
            borderTopColor: colors.border,
          }}
        >
          <Row style={{ justifyContent: 'space-between', gap: space.sm }}>
            <Text style={[type.mono, { flex: 1 }]}>
              {clock(row.started_at)}
              {row.duration_s ? `  ${row.duration_s.toFixed(1)}s` : ''}
              {row.place_name ? `  ${row.place_name}` : ''}
            </Text>
            {row.speaker_name ? (
              <Badge
                label={row.speaker_name}
                color={row.speaker_person_id === 'self' ? colors.accent : undefined}
              />
            ) : null}
            {row.act ? <ActBadge act={row.act} /> : null}
          </Row>
          <Text
            style={[
              type.body,
              { marginTop: space.xs },
              // Ordinary speech is dimmed rather than hidden: most of a
              // conversation is not a commitment, and removing it would make
              // the extraction look more certain than it is.
              row.act ? null : { color: colors.textDim },
            ]}
          >
            {row.text}
          </Text>
          {row.item_title && row.item_title !== row.text ? (
            <Text style={[type.tiny, { marginTop: space.xs }]}>
              became: {row.item_title}
              {row.item_owner && row.item_owner !== 'unknown'
                ? ` (${row.item_owner})`
                : ''}
            </Text>
          ) : null}
          {picking === row.id ? (
            <SpeakerPicker row={row} sessionId={sessionId} onDone={() => setPicking(null)} />
          ) : null}
        </Tap>
      ))}

      {utterances.length > COLLAPSED ? (
        <Row style={{ marginTop: space.md }}>
          <Button
            title={
              expanded
                ? 'Show less'
                : `Show all ${utterances.length} sentences`
            }
            variant="ghost"
            onPress={() => setExpanded(!expanded)}
          />
        </Row>
      ) : null}
    </Card>
  );
}
