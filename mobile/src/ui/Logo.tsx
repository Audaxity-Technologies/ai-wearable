/**
 * The Audaxity mark.
 *
 * One component so the asset, its aspect ratio and its padding are decided
 * once. The source PNG is already square with transparent padding, so
 * every place it appears can set a single `size` and trust the result.
 */

import { Image } from 'expo-image';
import { View } from 'react-native';
import { Text } from './Text';

import { colors, space, type } from '@/ui/theme';

const MARK = require('../../assets/images/audaxity-mark.png');

export function Logo({ size = 64 }: { size?: number }) {
  return (
    <Image
      source={MARK}
      style={{ width: size, height: size }}
      contentFit="contain"
      // The mark is a flat vector; there is nothing to fade in and a
      // transition here reads as the screen loading slowly.
      transition={0}
      accessibilityLabel="Audaxity"
    />
  );
}

/** The mark with the name under it. For the sign-in screen and nothing else. */
export function Wordmark({
  size = 88,
  tagline = 'Your conversations, remembered.',
}: {
  size?: number;
  tagline?: string | null;
}) {
  return (
    <View style={{ alignItems: 'center', gap: space.sm }}>
      <Logo size={size} />
      <Text style={[type.title, { letterSpacing: 0.5 }]}>Audaxity</Text>
      {tagline ? (
        <Text style={[type.dim, { textAlign: 'center', color: colors.textDim }]}>
          {tagline}
        </Text>
      ) : null}
    </View>
  );
}
