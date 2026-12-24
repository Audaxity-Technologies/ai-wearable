/**
 * The parts every proposal card shares: what kind of thing it is, why it
 * was proposed, and the question asked before one is thrown away.
 *
 * "Why" is folded by default. The decision (what, when, yes or no) is what
 * the card is for; the reasoning is there for anyone who doubts it, one tap
 * away, with the words it came from.
 */

import { useState, type ReactNode } from 'react';
import { StyleSheet, View } from 'react-native';
import Animated, { FadeIn } from 'react-native-reanimated';

import { Button, Quote } from './components';
import { Icon, type IconName } from './Icon';
import { Tap } from './motion';
import { Text } from './Text';
import { alpha, colors, radius, space, type, themed } from './theme';

export function ActionHead({
  icon,
  tint,
  label,
  title,
  flag,
}: {
  icon: IconName;
  tint: string;
  label: string;
  title: string;
  /** Something to settle before this can be approved. */
  flag?: string | null;
}) {
  return (
    <View style={styles.head}>
      <View style={[styles.icon, { backgroundColor: tint }]}>
        <Icon name={icon} size={22} color={colors.onPastel} />
      </View>
      <View style={{ flex: 1, gap: 2 }}>
        <View style={styles.labelRow}>
          <Text style={type.label}>{label}</Text>
          {flag ? (
            <View style={styles.flag}>
              <Text style={styles.flagText}>{flag}</Text>
            </View>
          ) : null}
        </View>
        <Text style={type.heading}>{title}</Text>
      </View>
    </View>
  );
}

export function Why({
  reason,
  quote,
  onOpen,
  children,
}: {
  reason?: string | null;
  quote?: string | null;
  /** Opens the conversation it came from; absent when there is none. */
  onOpen?: () => void;
  children?: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  if (!reason && !quote && !onOpen) return null;
  return (
    <View style={styles.why}>
      <Tap
       
        accessibilityState={{ expanded: open }}
        accessibilityLabel="Why this was suggested"
        onPress={() => setOpen(!open)}
        style={styles.whyHead}
      >
        <Icon name="lightbulb" size={16} color={colors.textDim} />
        <Text style={[type.dim, { flex: 1 }]} numberOfLines={open ? undefined : 1}>
          {open || !reason ? 'Why this was suggested' : reason}
        </Text>
        <Icon name={open ? 'expand_less' : 'expand_more'} size={20} color={colors.textFaint} />
      </Tap>
      {open ? (
        <Animated.View entering={FadeIn.duration(220)} style={styles.whyBody}>
          {reason ? <Text style={type.dim}>{reason}</Text> : null}
          {quote ? <Quote text={quote} /> : null}
          {children}
          {onOpen ? (
            <Tap accessibilityRole="link" onPress={onOpen} style={styles.link}>
              <Text style={styles.linkText}>See the conversation</Text>
              <Icon name="arrow_forward" size={16} color={colors.accent} />
            </Tap>
          ) : null}
        </Animated.View>
      ) : null}
    </View>
  );
}

/** Asked in place, where the button was, before a proposal is dropped. */
export function ConfirmDrop({
  question,
  yes,
  busy,
  onYes,
  onNo,
}: {
  question: string;
  yes: string;
  busy?: boolean;
  onYes: () => void;
  onNo: () => void;
}) {
  return (
    <Animated.View entering={FadeIn.duration(180)} style={styles.confirm}>
      <Text style={[type.dim, { color: colors.text }]}>{question}</Text>
      <View style={styles.confirmRow}>
        <Button title={yes} variant="danger" loading={busy} onPress={onYes} style={{ flex: 1 }} />
        <Button title="Keep it" variant="secondary" disabled={busy} onPress={onNo} style={{ flex: 1 }} />
      </View>
    </Animated.View>
  );
}

const styles = themed(() =>
  StyleSheet.create({
    head: { flexDirection: 'row', alignItems: 'flex-start', gap: space.md },
    icon: {
      width: 44,
      height: 44,
      borderRadius: 16,
      alignItems: 'center',
      justifyContent: 'center',
    },
    labelRow: { flexDirection: 'row', alignItems: 'center', gap: space.sm, minHeight: 20 },
    flag: {
      paddingHorizontal: space.sm,
      paddingVertical: 2,
      borderRadius: radius.pill,
      backgroundColor: alpha(colors.warning, 0.2),
    },
    flagText: { fontSize: 11.5, fontWeight: '600', color: colors.warning },
    why: {
      marginTop: space.md,
      borderRadius: radius.md,
      backgroundColor: colors.surfaceAlt,
      overflow: 'hidden',
    },
    whyHead: {
      flexDirection: 'row',
      alignItems: 'center',
      gap: space.sm,
      minHeight: 44,
      paddingHorizontal: space.md,
    },
    whyBody: { paddingHorizontal: space.md, paddingBottom: space.md, gap: space.xs },
    link: {
      flexDirection: 'row',
      alignItems: 'center',
      gap: space.xs,
      minHeight: 44,
      alignSelf: 'flex-start',
    },
    linkText: { fontSize: 14, fontWeight: '600', color: colors.accent },
    confirm: {
      marginTop: space.md,
      padding: space.md,
      gap: space.md,
      borderRadius: radius.md,
      backgroundColor: colors.dangerSoft,
    },
    confirmRow: { flexDirection: 'row', gap: space.sm },
  }),
);
