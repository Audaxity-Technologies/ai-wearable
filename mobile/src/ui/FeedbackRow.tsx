/**
 * Was this any good? Two taps, and it changes the next one.
 *
 * A thumbs down is saved at once, then asks why. A reason or a note becomes
 * a standing instruction, and the row says which, because an assistant that
 * quietly changes how it behaves is one you cannot correct. Every
 * instruction can be removed under "About you".
 */

import { useState } from 'react';
import { StyleSheet, TextInput, View } from 'react-native';

import { useSendFeedback } from '@/api/hooks';
import type { FeedbackReason, FeedbackTarget, Rating } from '@/api/types';
import { Button, Row } from './components';
import { Icon } from './Icon';
import { Tap } from './motion';
import { Text } from './Text';
import { colors, radius, space, type, themed } from './theme';

const REASONS: { value: FeedbackReason; label: string }[] = [
  { value: 'wrong', label: 'Wrong' },
  { value: 'too_long', label: 'Too long' },
  { value: 'too_short', label: 'Too short' },
  { value: 'too_vague', label: 'Too vague' },
  { value: 'too_formal', label: 'Too formal' },
  { value: 'too_casual', label: 'Too casual' },
];

export function FeedbackRow({
  target,
  targetId,
}: {
  target: FeedbackTarget;
  targetId?: string;
}) {
  const send = useSendFeedback();
  const [id, setId] = useState<string | null>(null);
  const [rating, setRating] = useState<Rating | null>(null);
  const [asking, setAsking] = useState(false);
  const [reasons, setReasons] = useState<FeedbackReason[]>([]);
  const [note, setNote] = useState('');
  const [said, setSaid] = useState<string | null>(null);

  async function save(next: Rating, why: FeedbackReason[] = [], words = '') {
    setSaid(null);
    try {
      const receipt = await send.mutateAsync({
        id,
        target,
        target_id: targetId,
        rating: next,
        reasons: why,
        note: words,
      });
      setId(receipt.id);
      setRating(next);
      return receipt;
    } catch {
      setSaid('That could not be saved. Please try again.');
      return null;
    }
  }

  async function onUp() {
    setAsking(false);
    setReasons([]);
    setNote('');
    if (await save('up')) setSaid('Noted.');
  }

  async function onDown() {
    if (await save('down')) setAsking(true);
  }

  async function onWhy() {
    const receipt = await save('down', reasons, note.trim());
    if (!receipt) return;
    setAsking(false);
    setSaid(
      receipt.learnt.length > 0
        ? `From now on: ${receipt.learnt.map((p) => p.text).join(' ')}`
        : 'Noted.',
    );
  }

  return (
    <View style={{ marginTop: space.sm }}>
      <Row>
        <Text style={[type.dim, { flex: 1 }]}>
          {said ?? (target === 'draft' ? 'Is this how you would say it?' : 'Was this a good answer?')}
        </Text>
        <Tap
          accessibilityLabel="Good"
          disabled={send.isPending}
          onPress={() => void onUp()}
          style={styles.thumb}
        >
          <Icon
            name="thumb_up"
            size={22}
            color={rating === 'up' ? colors.success : colors.text}
          />
        </Tap>
        <Tap
          accessibilityLabel="Not good"
          disabled={send.isPending}
          onPress={() => void onDown()}
          style={styles.thumb}
        >
          <Icon
            name="thumb_down"
            size={22}
            color={rating === 'down' ? colors.danger : colors.text}
          />
        </Tap>
      </Row>

      {asking ? (
        <View style={{ gap: space.sm, marginTop: space.sm }}>
          <Row style={{ flexWrap: 'wrap' }}>
            {REASONS.map(({ value, label }) => {
              const on = reasons.includes(value);
              return (
                <Tap
                  key={value}
                  accessibilityLabel={on ? `${label}, chosen` : label}
                  onPress={() =>
                    setReasons(
                      on ? reasons.filter((r) => r !== value) : [...reasons, value],
                    )
                  }
                  style={[styles.chip, on ? { backgroundColor: colors.ink } : null]}
                >
                  <Text style={[type.dim, { color: on ? colors.onInk : colors.text }]}>
                    {label}
                  </Text>
                </Tap>
              );
            })}
          </Row>
          <TextInput
            value={note}
            onChangeText={setNote}
            maxLength={200}
            placeholder="What should it do instead?"
            placeholderTextColor={colors.textFaint}
            style={styles.note}
          />
          <Button
            title="Save"
            variant="secondary"
            onPress={() => void onWhy()}
            loading={send.isPending}
            disabled={reasons.length === 0 && !note.trim()}
          />
        </View>
      ) : null}
    </View>
  );
}

const styles = themed(() => StyleSheet.create({
  thumb: {
    padding: space.md,
    borderRadius: radius.pill,
    backgroundColor: colors.surfaceAlt,
  },
  chip: {
    backgroundColor: colors.surfaceAlt,
    borderRadius: radius.lg,
    paddingHorizontal: space.md,
    paddingVertical: space.sm,
  },
  note: {
    color: colors.text,
    backgroundColor: colors.surfaceAlt,
    borderRadius: radius.md,
    padding: space.md,
    fontSize: 15,
  },
}));
