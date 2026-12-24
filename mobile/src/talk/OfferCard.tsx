/**
 * What a "yes" would do, while Audaxity is asking for one.
 *
 * Yes and No work by touch from the first moment: in a noisy room, for
 * somebody who would rather not say it aloud, or when the voice could not
 * be told apart from someone else's. The words on it are the ones the
 * server checks, not the model's own.
 */

import { StyleSheet, View } from 'react-native';
import Animated, { FadeInDown, FadeOut } from 'react-native-reanimated';

import { Button, Row } from '@/ui/components';
import { Icon } from '@/ui/Icon';
import { Text } from '@/ui/Text';
import { colors, radius, space, themed, type } from '@/ui/theme';

import type { Decided, Offer } from './conversation';

const ASKING = { approve: 'Set this?', remove: 'Remove this?', done: 'Is this done?' } as const;
const DONE = { approve: 'Approved', remove: 'Removed', done: 'Marked as done' } as const;

export function OfferCard({ offer, onAnswer }: { offer: Offer; onAnswer: (yes: boolean) => void }) {
  return (
    <Animated.View key={offer.offer} entering={FadeInDown.duration(220)} exiting={FadeOut.duration(120)} style={styles.card}>
      <Text style={type.label}>{ASKING[offer.decision]}</Text>
      {offer.items.map((item) => (
        <View key={item.title}>
          <Text style={type.heading}>{item.title}</Text>
          {item.when ? <Text style={[type.body, { color: colors.textDim }]}>{upper(item.when)}</Text> : null}
        </View>
      ))}
      <Text accessibilityLiveRegion="polite" style={type.dim}>
        {offer.state === 'tap' ? 'This one needs a tap.' : 'Say yes, or tap.'}
      </Text>
      <Row style={{ gap: space.sm }}>
        <Button title="No" variant="secondary" onPress={() => onAnswer(false)} style={{ flex: 1 }} />
        <Button title="Yes" onPress={() => onAnswer(true)} style={{ flex: 1 }} />
      </Row>
    </Animated.View>
  );
}

export function WhoCard({ onConfirm }: { onConfirm: () => void }) {
  return (
    <Animated.View entering={FadeInDown.duration(220)} style={styles.card}>
      <Row style={{ gap: space.sm }}>
        <Icon name="lock" size={20} color={colors.warning} />
        <Text style={type.heading}>Is that you?</Text>
      </Row>
      <Text style={type.dim}>
        That did not sound like your voice, so nothing private will be said
        until you confirm.
      </Text>
      <Button title="It’s me" onPress={onConfirm} />
    </Animated.View>
  );
}

export function DecidedLine({ decided }: { decided: Decided }) {
  return (
    <Animated.View entering={FadeInDown.duration(220)} style={styles.line}>
      {decided.done.length > 0 ? (
        <Row style={{ gap: space.sm }}>
          <Icon name="check_circle" size={18} color={colors.success} />
          <Text style={[type.dim, { color: colors.text, flex: 1 }]}>
            {DONE[decided.decision]}: {decided.done.join(', ')}
          </Text>
        </Row>
      ) : null}
      {decided.failed.map((why) => (
        <Row key={why} style={{ gap: space.sm }}>
          <Icon name="error" size={18} color={colors.danger} />
          <Text style={[type.dim, { color: colors.text, flex: 1 }]}>Not done. {why}</Text>
        </Row>
      ))}
    </Animated.View>
  );
}

const upper = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

const styles = themed(() =>
  StyleSheet.create({
    card: {
      marginHorizontal: space.lg,
      marginBottom: space.md,
      padding: space.lg,
      gap: space.sm,
      borderRadius: radius.xl,
      backgroundColor: colors.surface,
      borderWidth: 1,
      borderColor: colors.border,
      maxWidth: 520,
      width: '92%',
      alignSelf: 'center',
    },
    line: { marginHorizontal: space.xl, marginBottom: space.md, gap: space.xs, maxWidth: 520, alignSelf: 'center' },
  }),
);
