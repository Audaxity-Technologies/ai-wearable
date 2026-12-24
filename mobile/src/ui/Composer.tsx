/**
 * The question box. One of these exists on the Ask tab, and it is the same
 * one on the landing page and in the conversation: the tab moves it, it is
 * never swapped for a copy, so the text, the cursor and the focus survive.
 *
 * Three ways to say something, kept visibly apart:
 *
 *   type   the box itself; Enter sends on a keyboard, Shift+Enter breaks
 *   mic    dictate one question (Ask mode only: the server answers a spoken
 *          question through Ask, so offering it in Recall would mislead)
 *   Live   a pill with the word on it: leaves for the full voice conversation
 *
 * The mode switch (Ask / Recall) sits in the box because it changes what
 * the next question does, not where you are.
 */

import { useEffect, useState, type ComponentRef, type RefObject } from 'react';
import { ActivityIndicator, Platform, StyleSheet, TextInput, View } from 'react-native';
import Animated, {
  interpolateColor,
  useAnimatedStyle,
  useSharedValue,
  withTiming,
  type SharedValue,
} from 'react-native-reanimated';

import { LevelBars } from './glow';
import { Icon } from './Icon';
import { Tap } from './motion';
import { Text } from './Text';
import { alpha, colors, font, radius, space, type, themed } from './theme';

export type AskMode = 'ask' | 'recall';

export function Composer({
  inputRef,
  value,
  onChange,
  onSubmit,
  onMic,
  onLive,
  onFocus,
  mode,
  onMode,
  listening,
  busy,
  level,
  placeholder,
}: {
  inputRef?: RefObject<ComponentRef<typeof TextInput> | null>;
  value: string;
  onChange: (text: string) => void;
  onSubmit: () => void;
  /** Absent hides the mic (dictation is not available in this mode). */
  onMic?: () => void;
  onLive: () => void;
  onFocus?: (focused: boolean) => void;
  mode: AskMode;
  onMode: (mode: AskMode) => void;
  listening: boolean;
  busy: boolean;
  level: SharedValue<number>;
  placeholder: string;
}) {
  const [height, setHeight] = useState(24);
  const lit = useSharedValue(0);
  const typed = value.trim().length > 0;
  const ready = typed && !busy;

  useEffect(() => {
    if (listening) lit.set(withTiming(1, { duration: 180 }));
  }, [listening, lit]);

  const edge = useAnimatedStyle(() => ({
    borderColor: interpolateColor(lit.get(), [0, 1], [colors.border, colors.accent]),
  }));
  const halo = useAnimatedStyle(() => ({ opacity: lit.get() }));

  return (
    <View>
      <Animated.View pointerEvents="none" style={[styles.halo, halo]} />
      <Animated.View style={[styles.box, edge]}>
        {listening ? (
          <View style={styles.hearing}>
            <LevelBars level={level} />
            <Text style={[type.dim, { marginLeft: space.sm }]}>Listening… tap stop to ask</Text>
          </View>
        ) : (
          <TextInput
            ref={inputRef}
            value={value}
            onChangeText={onChange}
            placeholder={placeholder}
            placeholderTextColor={colors.textFaint}
            style={[styles.input, { height: Math.min(132, Math.max(24, height)) }]}
            multiline
            onContentSizeChange={(e) => setHeight(e.nativeEvent.contentSize.height)}
            onFocus={() => {
              lit.set(withTiming(1, { duration: 180 }));
              onFocus?.(true);
            }}
            onBlur={() => {
              lit.set(withTiming(0, { duration: 180 }));
              onFocus?.(false);
            }}
            onKeyPress={(e) => {
              // A real keyboard: Enter sends, Shift+Enter is a new line.
              const key = e.nativeEvent as { key: string; shiftKey?: boolean };
              if (Platform.OS === 'web' && key.key === 'Enter' && !key.shiftKey) {
                e.preventDefault();
                onSubmit();
              }
            }}
            accessibilityLabel="Your question"
          />
        )}

        <View style={styles.tools}>
          <View style={styles.modes} accessibilityRole="tablist">
            {(['ask', 'recall'] as const).map((m) => (
              <Tap
                key={m}
               
                accessibilityRole="tab"
                accessibilityState={{ selected: mode === m }}
                accessibilityLabel={
                  m === 'ask' ? 'Ask: a summarised answer' : 'Recall: the exact words'
                }
                onPress={() => onMode(m)}
                style={[styles.mode, mode === m && styles.modeOn]}
              >
                <Text style={[styles.modeText, mode === m && { color: colors.text }]}>
                  {m === 'ask' ? 'Ask' : 'Recall'}
                </Text>
              </Tap>
            ))}
          </View>

          <View style={{ flex: 1 }} />

          {!listening ? (
            <Tap
              accessibilityRole="button"
              accessibilityLabel="Start a live voice conversation"
              onPress={onLive}
              style={styles.live}
            >
              <Icon name="graphic_eq" size={16} color={colors.accent} />
              <Text style={styles.liveText}>Live</Text>
            </Tap>
          ) : null}

          {onMic && (!typed || listening) ? (
            <Tap
              accessibilityRole="button"
              accessibilityLabel={listening ? 'Stop and ask' : 'Dictate a question'}
              disabled={busy}
              onPress={onMic}
              style={[styles.tool, listening && { backgroundColor: colors.coral, borderColor: colors.coral }]}
            >
              <Icon name={listening ? 'stop' : 'mic'} size={20} color={listening ? colors.onPastel : colors.text} />
            </Tap>
          ) : null}

          {!listening ? (
            <Tap
              accessibilityRole="button"
              accessibilityLabel="Send"
              accessibilityState={{ disabled: !ready }}
              disabled={!ready}
              onPress={onSubmit}
              style={[styles.send, !ready && styles.sendIdle]}
            >
              {busy ? (
                <ActivityIndicator size="small" color={colors.textDim} />
              ) : (
                <Icon name="arrow_upward" size={20} color={ready ? colors.onInk : colors.textFaint} />
              )}
            </Tap>
          ) : null}
        </View>
      </Animated.View>
    </View>
  );
}

const styles = themed(() =>
  StyleSheet.create({
    halo: {
      position: 'absolute',
      top: 0,
      right: 0,
      bottom: 0,
      left: 0,
      borderRadius: radius.xl,
      boxShadow: `0 0 0 4px ${alpha(colors.accent, 0.14)}, 0 10px 32px ${alpha(colors.accent, 0.22)}`,
    },
    box: {
      borderRadius: radius.xl,
      borderWidth: 1,
      backgroundColor: colors.surface,
      paddingHorizontal: space.lg,
      paddingTop: space.lg,
      paddingBottom: space.md,
      gap: space.md,
      boxShadow: `0 6px 24px ${alpha('#000000', 0.1)}`,
    },
    input: {
      color: colors.text,
      fontFamily: font.body,
      fontSize: 17,
      lineHeight: 24,
      padding: 0,
      textAlignVertical: 'top',
      ...(Platform.OS === 'web' ? { outlineStyle: 'none' as never } : null),
    },
    hearing: { flexDirection: 'row', alignItems: 'center', height: 30 },
    tools: { flexDirection: 'row', alignItems: 'center', gap: space.sm },
    modes: {
      flexDirection: 'row',
      padding: 3,
      borderRadius: radius.pill,
      backgroundColor: colors.surfaceAlt,
    },
    mode: {
      height: 38,
      minWidth: 48,
      paddingHorizontal: space.md,
      borderRadius: radius.pill,
      alignItems: 'center',
      justifyContent: 'center',
    },
    modeOn: { backgroundColor: colors.surface, boxShadow: `0 1px 4px ${alpha('#000000', 0.14)}` },
    modeText: { fontFamily: font.bodySemi, fontSize: 13, color: colors.textDim },
    live: {
      flexDirection: 'row',
      alignItems: 'center',
      gap: 6,
      height: 44,
      paddingHorizontal: space.md,
      borderRadius: radius.pill,
      backgroundColor: colors.accentSoft,
    },
    liveText: { fontFamily: font.bodySemi, fontSize: 13, color: colors.accent },
    tool: {
      width: 44,
      height: 44,
      borderRadius: 22,
      alignItems: 'center',
      justifyContent: 'center',
      borderWidth: 1,
      borderColor: colors.border,
    },
    send: {
      width: 44,
      height: 44,
      borderRadius: 22,
      alignItems: 'center',
      justifyContent: 'center',
      backgroundColor: colors.ink,
    },
    sendIdle: { backgroundColor: colors.surfaceAlt },
  }),
);
