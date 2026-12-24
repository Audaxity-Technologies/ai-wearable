/** Offered once, when there is something here worth locking. */

import { useRouter } from 'expo-router';
import { StyleSheet, View } from 'react-native';

import { useLock } from '@/store/lock';
import { Button, Row } from './components';
import { Icon } from './Icon';
import { Tap } from './motion';
import { Text } from './Text';
import { colors, radius, space, themed, type } from './theme';

const ENOUGH_TO_LOCK = 5;

export function LockOffer({ conversations }: { conversations: number }) {
  const router = useRouter();
  const { on, offered, hydrated, remember } = useLock();
  if (!hydrated || on || offered || conversations < ENOUGH_TO_LOCK) return null;
  return (
    <View style={styles.card}>
      <Row style={{ gap: space.md, alignItems: 'flex-start' }}>
        <Icon name="lock" size={22} color={colors.onPastel} />
        <View style={{ flex: 1 }}>
          <Text style={[type.body, { color: colors.onPastel, fontWeight: '600' }]}>
            Lock Audaxity with your own PIN?
          </Text>
          <Text style={[type.dim, { color: colors.onPastel, marginTop: 2 }]}>
            If you hand someone your phone, they could read everything here.
          </Text>
        </View>
      </Row>
      <Row style={{ gap: space.sm, marginTop: space.md }}>
        <Button
          title="Set it up"
          onPress={() => {
            remember({ offered: true });
            router.push('/privacy');
          }}
          style={{ flex: 1 }}
        />
        <Tap onPress={() => remember({ offered: true })} accessibilityLabel="No thanks" style={styles.no}>
          <Text style={[type.body, { color: colors.onPastel, fontWeight: '600' }]}>No thanks</Text>
        </Tap>
      </Row>
    </View>
  );
}

const styles = themed(() =>
  StyleSheet.create({
    no: { flex: 1, minHeight: 44, alignItems: 'center', justifyContent: 'center' },
    card: { backgroundColor: colors.mint, borderRadius: radius.lg, padding: space.lg },
  }),
);
