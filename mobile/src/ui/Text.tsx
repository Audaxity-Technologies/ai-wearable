/**
 * Text in the app's typeface.
 *
 * Every screen imports `Text` from here rather than from react-native, so
 * the whole app is set in Inter without each style naming a font. A style's
 * `fontWeight` picks the matching Inter file: Android cannot bold a custom
 * font by weight alone, it needs the bold file. A style that names its own
 * `fontFamily` (headings in Bricolage, accents in Instrument Serif) is left
 * exactly as written.
 */

import { createContext, useContext } from 'react';
import { StyleSheet, Text as NativeText, type TextProps } from 'react-native';

import { colors, font } from './theme';

const BY_WEIGHT: Record<string, string> = {
  '100': font.body,
  '200': font.body,
  '300': font.body,
  '400': font.body,
  normal: font.body,
  '500': font.bodyMedium,
  '600': font.bodySemi,
  '700': font.bodyBold,
  '800': font.bodyBold,
  '900': font.bodyBold,
  bold: font.bodyBold,
};

/** True inside another Text: nested text inherits, so it is left alone. */
const Nested = createContext(false);

export function Text({ style, ...props }: TextProps) {
  const nested = useContext(Nested);
  const flat = StyleSheet.flatten(style) ?? {};
  if (nested && !flat.fontWeight) {
    return <NativeText {...props} style={style} />;
  }
  // Bricolage and Instrument Serif are kept as written. Inter is resolved
  // by weight, so `[type.body, { fontWeight: '600' }]` still turns bold.
  if (flat.fontFamily && !flat.fontFamily.startsWith('Inter_')) {
    return (
      <Nested.Provider value>
        <NativeText {...props} style={[nested ? null : { color: colors.text }, style]} />
      </Nested.Provider>
    );
  }
  const family = flat.fontWeight
    ? (BY_WEIGHT[String(flat.fontWeight)] ?? font.body)
    : (flat.fontFamily ?? font.body);
  return (
    <Nested.Provider value>
      <NativeText
        {...props}
        style={[nested ? null : { color: colors.text }, style, { fontFamily: family, fontWeight: 'normal' }]}
      />
    </Nested.Provider>
  );
}
