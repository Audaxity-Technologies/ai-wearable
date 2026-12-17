/**
 * One icon set for the whole app: Google's Material Symbols.
 *
 * They come with `expo-symbols`, already installed, and draw from a font
 * bundled into the app, so they work offline and need no new package.
 * Before this, tabs used text glyphs (● ◷ ☰ ✓ ☑ ?), which look different
 * on every phone and say nothing about what a tab holds.
 */

import { SymbolView, type AndroidSymbol } from 'expo-symbols';
import { type ColorValue } from 'react-native';
import { Text } from './Text';

import { colors } from './theme';

export type IconName = AndroidSymbol;

export function Icon({
  name,
  size = 22,
  color = colors.text,
}: {
  name: IconName;
  size?: number;
  color?: ColorValue;
}) {
  return (
    <SymbolView
      name={{ android: name, web: name }}
      size={size}
      tintColor={color}
      // iOS gets no SF name here; the dot keeps the layout if ever built there.
      fallback={<Text style={{ color, fontSize: size * 0.6 }}>•</Text>}
    />
  );
}
