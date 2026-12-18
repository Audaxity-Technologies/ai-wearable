/** Shared presentational pieces. */

import { ReactNode } from 'react';
import {
  ActivityIndicator,
  Pressable,
  StyleSheet,
  View,
  ViewStyle,
} from 'react-native';
import { Text } from './Text';

import { Icon, type IconName } from './Icon';
import { Tap } from './motion';
import { actColors, alpha, colors, font, radius, space, type, themed } from './theme';

export function Screen({ children }: { children: ReactNode }) {
  return <View style={styles.screen}>{children}</View>;
}

export function Card({
  children,
  style,
}: {
  children: ReactNode;
  style?: ViewStyle;
}) {
  return <View style={[styles.card, style]}>{children}</View>;
}

export function Badge({
  label,
  color = colors.textDim,
}: {
  label: string;
  color?: string;
}) {
  return (
    <View style={[styles.badge, { backgroundColor: alpha(color, 0.22) }]}>
      <View style={[styles.badgeDot, { backgroundColor: color }]} />
      <Text style={styles.badgeText}>{label}</Text>
    </View>
  );
}

/** What people call them. The stored names are the extractor's. */
const ACT_WORDS: Record<string, string> = {
  commitment: 'promise',
  assignment: 'asked to do',
  requirement: 'needed',
  suggestion: 'idea',
  discussion: 'talked about',
};

/** A speech-act chip. The colour carries the distinction the product is built on. */
export function ActBadge({ act }: { act: string }) {
  return <Badge label={ACT_WORDS[act] ?? act} color={actColors[act] ?? colors.textDim} />;
}

export function Button({
  title,
  onPress,
  variant = 'primary',
  disabled,
  loading,
  style,
}: {
  title: string;
  onPress: () => void;
  variant?: 'primary' | 'secondary' | 'danger' | 'ghost';
  disabled?: boolean;
  loading?: boolean;
  style?: ViewStyle;
}) {
  const palette = {
    primary: { bg: colors.ink, fg: colors.onInk, border: colors.ink },
    secondary: { bg: colors.surfaceAlt, fg: colors.text, border: colors.surfaceAlt },
    danger: { bg: colors.dangerSoft, fg: colors.danger, border: colors.dangerSoft },
    ghost: { bg: 'transparent', fg: colors.textDim, border: 'transparent' },
  }[variant];

  return (
    <Tap
      accessibilityLabel={title}
      onPress={onPress}
      disabled={disabled || loading}
      style={[
        styles.button,
        {
          backgroundColor: palette.bg,
          borderColor: palette.border,
          opacity: disabled || loading ? 0.45 : 1,
        },
        style,
      ]}
    >
      {loading ? (
        <ActivityIndicator color={palette.fg} size="small" />
      ) : (
        <Text numberOfLines={1} adjustsFontSizeToFit style={[styles.buttonText, { color: palette.fg }]}>
          {title}
        </Text>
      )}
    </Tap>
  );
}

export function EmptyState({
  title,
  detail,
}: {
  title: string;
  detail?: string;
}) {
  return (
    <View style={styles.empty}>
      <Text style={styles.emptyTitle}>{title}</Text>
      {detail ? <Text style={styles.emptyDetail}>{detail}</Text> : null}
    </View>
  );
}

export function ErrorBanner({ message }: { message: string }) {
  return (
    <View style={styles.errorBanner}>
      <Text style={styles.errorText}>{message}</Text>
    </View>
  );
}

export function Loading({ label }: { label?: string }) {
  return (
    <View style={styles.empty}>
      <ActivityIndicator color={colors.accent} />
      {label ? <Text style={styles.emptyDetail}>{label}</Text> : null}
    </View>
  );
}

/**
 * Verbatim evidence from the transcript.
 *
 * Every extracted claim shows the words it came from — that is what makes
 * "why is this here?" answerable without leaving the screen.
 */
export function Quote({ text }: { text: string }) {
  return (
    <View style={styles.quote}>
      <Text style={styles.quoteText}>&ldquo;{text}&rdquo;</Text>
    </View>
  );
}

/**
 * One destination in a list of them.
 *
 * Replaces a row of identical secondary buttons, which had two problems:
 * six of them ran off the edge of the screen with no wrap, and giving
 * "Settings" and "Open loops" the same weight made the user read all six
 * every time to find one. A row can hold a line saying what the thing is,
 * which a button cannot.
 */
export function NavRow({
  title,
  detail,
  onPress,
  tint,
  icon,
}: {
  title: string;
  detail?: string;
  onPress: () => void;
  tint?: string;
  icon?: IconName;
}) {
  return (
    <Pressable
      accessibilityRole="button"
      onPress={onPress}
      style={({ pressed }) => [
        styles.navRow,
        pressed && { backgroundColor: colors.surfaceAlt },
      ]}
    >
      {icon ? (
        <View style={[styles.navIcon, tint ? { backgroundColor: tint } : null]}>
          <Icon name={icon} size={20} color={tint ? colors.onPastel : colors.text} />
        </View>
      ) : null}
      <View style={{ flex: 1 }}>
        <Text style={[type.body, { fontWeight: '600' }]}>
          {title}
        </Text>
        {detail ? (
          <Text style={[type.tiny, { marginTop: 2 }]}>{detail}</Text>
        ) : null}
      </View>
      <Icon name="chevron_right" size={20} color={colors.textFaint} />
    </Pressable>
  );
}

export function Row({
  children,
  style,
}: {
  children: ReactNode;
  style?: ViewStyle;
}) {
  return <View style={[styles.row, style]}>{children}</View>;
}

const styles = themed(() => StyleSheet.create({
  navIcon: {
    width: 40,
    height: 40,
    borderRadius: 14,
    backgroundColor: colors.surfaceAlt,
    alignItems: 'center',
    justifyContent: 'center',
  },
  navRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.md,
    paddingVertical: space.md,
    paddingHorizontal: space.md,
    borderRadius: radius.md,
  },
  screen: { flex: 1, backgroundColor: colors.bg },
  card: {
    backgroundColor: colors.surface,
    borderRadius: radius.xl,
    padding: space.lg + 2,
    marginBottom: space.md,
  },
  badge: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 5,
    borderRadius: radius.pill,
    paddingHorizontal: 9,
    paddingVertical: 3,
    alignSelf: 'flex-start',
  },
  badgeDot: { width: 6, height: 6, borderRadius: 3 },
  badgeText: { fontSize: 11.5, fontWeight: '600', color: colors.text },
  button: {
    borderWidth: 1,
    borderRadius: radius.pill,
    paddingVertical: space.md + 1,
    paddingHorizontal: space.xl,
    alignItems: 'center',
    justifyContent: 'center',
    minHeight: 50,
  },
  buttonText: { fontSize: 15, fontWeight: '600' },
  empty: { padding: space.xl, alignItems: 'center', gap: space.sm },
  emptyTitle: { ...type.heading, textAlign: 'center' },
  emptyDetail: { ...type.dim, textAlign: 'center' },
  errorBanner: {
    backgroundColor: colors.dangerSoft,
    borderRadius: radius.lg,
    padding: space.md + 2,
    marginBottom: space.md,
  },
  errorText: { color: colors.danger, fontSize: 13, lineHeight: 18 },
  quote: {
    borderLeftWidth: 3,
    borderLeftColor: colors.butter,
    paddingLeft: space.md,
    marginTop: space.sm,
  },
  quoteText: { fontFamily: font.serifItalic, fontSize: 17, lineHeight: 22, color: colors.textDim },
  row: { flexDirection: 'row', alignItems: 'center', gap: space.sm },
}));
