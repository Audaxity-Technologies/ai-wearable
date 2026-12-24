/**
 * "Is it you?", over whatever is on screen, for the few things worth asking
 * twice: a private conversation, a copy of everything, the lock itself.
 */

import { useEffect } from 'react';
import { BackHandler, ScrollView, StyleSheet, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { useLock } from '@/store/lock';
import { Button } from '@/ui/components';
import { Text } from '@/ui/Text';
import { colors, space, themed, type } from '@/ui/theme';

import { UnlockPanel } from './UnlockPanel';

export function ProveSheet() {
  const proving = useLock((s) => s.proving);
  const insets = useSafeAreaInsets();
  useEffect(() => {
    if (!proving) return;
    const back = BackHandler.addEventListener('hardwareBackPress', () => {
      proving.answer(false);
      return true;
    });
    return () => back.remove();
  }, [proving]);
  if (!proving) return null;
  return (
    // Solid from the first frame: a fade that stalls would show what is behind.
    <View
      accessibilityViewIsModal
      style={[StyleSheet.absoluteFill, styles.sheet]}
    >
      <ScrollView
        keyboardShouldPersistTaps="handled"
        contentContainerStyle={[
          styles.page,
          { paddingTop: insets.top + space.xxl, paddingBottom: insets.bottom + space.lg },
        ]}
      >
        <View style={{ alignItems: 'center', gap: space.sm }}>
          <Text style={type.title} accessibilityRole="header">
            Is it you?
          </Text>
          <Text style={[type.dim, { textAlign: 'center', maxWidth: 300 }]}>{proving.why}</Text>
        </View>
        <UnlockPanel title="Confirm it is you" />
        <Button title="Cancel" variant="ghost" onPress={() => proving.answer(false)} />
      </ScrollView>
    </View>
  );
}

const styles = themed(() =>
  StyleSheet.create({
    sheet: { backgroundColor: colors.bg, zIndex: 100 },
    page: { flexGrow: 1, alignItems: 'center', justifyContent: 'space-between', gap: space.xl, paddingHorizontal: space.xl },
  }),
);
