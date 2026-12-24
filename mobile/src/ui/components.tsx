/** Shared presentational pieces. */

import { ReactNode } from 'react';
import {
  ActivityIndicator,
  Pressable,
  ScrollView,
  StyleSheet,
  View,
  ViewStyle,
} from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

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
  icon,
  tint,
  action,
}: {
  title: string;
  detail?: string;
  /** Drawn in a soft circle above the title. */
  icon?: IconName;
  tint?: string;
  action?: { title: string; onPress: () => void };
}) {
  return (
    <View style={styles.empty}>
      {icon ? (
        <View style={[styles.emptyIcon, { backgroundColor: tint ?? colors.surfaceAlt }]}>
          <Icon name={icon} size={28} color={tint ? colors.onPastel : colors.textDim} />
        </View>
      ) : null}
      <Text style={styles.emptyTitle}>{title}</Text>
      {detail ? <Text style={styles.emptyDetail}>{detail}</Text> : null}
      {action ? (
        <Button
          title={action.title}
          variant="secondary"
          onPress={action.onPress}
          style={{ marginTop: space.sm }}
        />
      ) : null}
    </View>
  );
}

/**
 * What went wrong, in words a person would use.
 *
 * Errors arrive as whatever the layer below threw ("NetworkError: Cannot
 * reach http://..."). The address of a server is not something to show on
 * a phone, and "Error:" in front of a sentence helps nobody.
 */
export function plainError(message: string): string {
  const text = message.replace(/^(\w*Error|Error):\s*/i, '').trim();
  if (/took too long/i.test(message)) return 'Audaxity took too long to answer. Please try again.';
  if (/cannot reach|can.t reach|failed to fetch|network request failed|timed? ?out/i.test(message)) {
    return 'Can’t reach Audaxity right now. Check your connection and try again.';
  }
  if (/^(401|403)\b|unauthor/i.test(text)) return 'Your sign-in has expired. Please sign in again.';
  if (/^5\d\d\b|internal server error/i.test(text)) {
    return 'Something went wrong on our side. Please try again in a moment.';
  }
  return text || 'Something went wrong. Please try again.';
}

export function ErrorBanner({
  message,
  onRetry,
}: {
  message: string;
  onRetry?: () => void;
}) {
  return (
    <View style={styles.errorBanner} accessibilityRole="alert">
      <Icon name="error" size={18} color={colors.danger} />
      <Text style={styles.errorText}>{plainError(message)}</Text>
      {onRetry ? (
        <Tap accessibilityLabel="Try again" onPress={onRetry} style={styles.errorRetry}>
          <Text style={styles.errorRetryText}>Try again</Text>
        </Tap>
      ) : null}
    </View>
  );
}

export function Loading({ label }: { label?: string }) {
  return (
    <View style={[styles.empty, { flex: 1, justifyContent: 'center' }]}>
      <ActivityIndicator color={colors.accent} />
      {label ? <Text style={styles.emptyDetail}>{label}</Text> : null}
    </View>
  );
}

/**
 * The top of a tab: its name, and one line saying where things stand.
 *
 * Drawn by the screen rather than the navigator, so every tab opens the
 * same way Home does: a title in the display face and a sentence under it.
 */
export function PageHeader({
  title,
  subtitle,
  right,
}: {
  title: string;
  subtitle?: string;
  right?: ReactNode;
}) {
  const insets = useSafeAreaInsets();
  return (
    <View style={[styles.pageHeader, { paddingTop: insets.top + space.lg }]}>
      <View style={{ flex: 1 }}>
        <Text style={type.title} accessibilityRole="header">
          {title}
        </Text>
        {subtitle ? <Text style={[type.dim, { marginTop: space.xs }]}>{subtitle}</Text> : null}
      </View>
      {right}
    </View>
  );
}

/**
 * A small action that is words rather than a filled button, but still big
 * enough to hit: 40 px tall, with room around the text.
 */
export function LinkButton({
  title,
  onPress,
  tone = 'accent',
  icon,
  disabled,
}: {
  title: string;
  onPress: () => void;
  tone?: 'accent' | 'danger' | 'success' | 'dim';
  icon?: IconName;
  disabled?: boolean;
}) {
  const color = {
    accent: colors.accent,
    danger: colors.danger,
    success: colors.success,
    dim: colors.textDim,
  }[tone];
  return (
    <Tap
      accessibilityLabel={title}
      disabled={disabled}
      onPress={onPress}
      style={[styles.linkButton, { backgroundColor: alpha(color, 0.12), opacity: disabled ? 0.45 : 1 }]}
    >
      {icon ? <Icon name={icon} size={15} color={color} /> : null}
      <Text style={[styles.linkButtonText, { color }]}>{title}</Text>
    </Tap>
  );
}

/** A row of filters that scrolls sideways when there are many. */
export function FilterChips({
  options,
  index,
  onChange,
}: {
  options: string[];
  index: number;
  onChange: (index: number) => void;
}) {
  return (
    <ScrollView
      horizontal
      showsHorizontalScrollIndicator={false}
      // Without this a sideways list stretches to fill a column and its
      // chips are cut off by whatever comes next.
      style={{ flexGrow: 0, flexShrink: 0 }}
      contentContainerStyle={styles.chips}
    >
      {options.map((label, i) => {
        const on = i === index;
        return (
          <Tap
            key={label}
            accessibilityRole="tab"
            accessibilityState={{ selected: on }}
            accessibilityLabel={label}
            onPress={() => onChange(i)}
            style={[styles.chip, on && styles.chipOn]}
          >
            <Text style={[styles.chipText, on && { color: colors.onInk }]}>{label}</Text>
          </Tap>
        );
      })}
    </ScrollView>
  );
}

/** Two or three views of one list. The chosen one is raised. */
export function Segmented<T extends string>({
  options,
  value,
  onChange,
}: {
  options: { value: T; label: string; count?: number }[];
  value: T;
  onChange: (value: T) => void;
}) {
  return (
    <View style={styles.segmented} accessibilityRole="tablist">
      {options.map((option) => {
        const on = option.value === value;
        return (
          <Tap
            key={option.value}
           
            accessibilityRole="tab"
            accessibilityState={{ selected: on }}
            accessibilityLabel={option.label}
            onPress={() => onChange(option.value)}
            style={[styles.segment, on && styles.segmentOn]}
          >
            <Text style={[styles.segmentText, on && { color: colors.text }]}>{option.label}</Text>
            {option.count ? (
              <View style={[styles.segmentCount, on && { backgroundColor: colors.accentSoft }]}>
                <Text style={[styles.segmentCountText, on && { color: colors.accent }]}>
                  {option.count}
                </Text>
              </View>
            ) : null}
          </Tap>
        );
      })}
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
  empty: { padding: space.xl, paddingTop: space.xxl, alignItems: 'center', gap: space.sm },
  emptyIcon: {
    width: 64,
    height: 64,
    borderRadius: 32,
    alignItems: 'center',
    justifyContent: 'center',
    marginBottom: space.sm,
  },
  emptyTitle: { ...type.heading, textAlign: 'center' },
  emptyDetail: { ...type.dim, textAlign: 'center', maxWidth: 320 },
  errorBanner: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.sm,
    backgroundColor: colors.dangerSoft,
    borderRadius: radius.lg,
    paddingVertical: space.md,
    paddingHorizontal: space.md + 2,
    marginBottom: space.md,
  },
  errorText: { flex: 1, color: colors.text, fontSize: 13.5, lineHeight: 19 },
  errorRetry: { minHeight: 36, justifyContent: 'center', paddingHorizontal: space.sm },
  errorRetryText: { fontSize: 13.5, fontWeight: '600', color: colors.danger },
  pageHeader: {
    flexDirection: 'row',
    alignItems: 'flex-end',
    gap: space.md,
    paddingHorizontal: space.lg,
    paddingBottom: space.md,
  },
  linkButton: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    minHeight: 40,
    paddingHorizontal: space.md,
    borderRadius: radius.pill,
  },
  linkButtonText: { fontSize: 13, fontWeight: '600' },
  chips: { gap: space.sm, paddingHorizontal: space.lg, paddingVertical: space.md },
  chip: {
    height: 40,
    justifyContent: 'center',
    paddingHorizontal: space.lg,
    borderRadius: radius.pill,
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.border,
  },
  chipOn: { backgroundColor: colors.ink, borderColor: colors.ink },
  chipText: { fontSize: 14, fontWeight: '500', color: colors.textDim },
  segmented: {
    flexDirection: 'row',
    padding: 4,
    borderRadius: radius.pill,
    backgroundColor: colors.surfaceAlt,
  },
  segment: {
    flex: 1,
    flexDirection: 'row',
    gap: space.sm,
    height: 40,
    borderRadius: radius.pill,
    alignItems: 'center',
    justifyContent: 'center',
  },
  segmentOn: { backgroundColor: colors.surface, boxShadow: `0 1px 4px ${alpha('#000000', 0.14)}` },
  segmentText: { fontSize: 14, fontWeight: '600', color: colors.textDim },
  segmentCount: {
    minWidth: 22,
    height: 22,
    paddingHorizontal: 6,
    borderRadius: 11,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: alpha(colors.textFaint, 0.25),
  },
  segmentCountText: { fontSize: 12, fontWeight: '600', color: colors.textDim },
  quote: {
    borderLeftWidth: 3,
    borderLeftColor: colors.butter,
    paddingLeft: space.md,
    marginTop: space.sm,
  },
  quoteText: { fontFamily: font.serifItalic, fontSize: 17, lineHeight: 22, color: colors.textDim },
  row: { flexDirection: 'row', alignItems: 'center', gap: space.sm },
}));
