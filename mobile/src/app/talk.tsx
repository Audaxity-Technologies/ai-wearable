/**
 * Talk: a spoken conversation with your own memory.
 *
 * One button. Everything else on the screen is there to be glanced at: what
 * was heard (so a misheard question is visible), what was said, and the
 * conversations it came from. Hindi, English or both.
 */

import { useRouter } from 'expo-router';
import type React from 'react';
import { useEffect, useRef } from 'react';
import { ScrollView, StyleSheet, View } from 'react-native';

import type { Phase } from '@/talk/conversation';
import { useTalk } from '@/talk/useTalk';
import { Card, EmptyState, ErrorBanner, NavRow, Screen } from '@/ui/components';
import { Icon } from '@/ui/Icon';
import { Pulse, Tap } from '@/ui/motion';
import { Text } from '@/ui/Text';
import { colors, formatDate, radius, space, type, themed } from '@/ui/theme';

const SAYING: Record<Phase, string> = {
  idle: 'Tap to talk',
  connecting: 'Connecting…',
  listening: 'Listening. Just speak.',
  looking: 'Looking through your conversations…',
  ended: 'Tap to talk again',
};

export default function TalkScreen() {
  const { talk, speaking, error, paused, available, start, stop } = useTalk();
  const router = useRouter();
  const scroll = useRef<React.ComponentRef<typeof ScrollView>>(null);
  const live = !['idle', 'ended'].includes(talk.phase);
  const words = talk.lines.reduce((n, line) => n + line.text.length, 0);

  useEffect(() => {
    scroll.current?.scrollToEnd({ animated: true });
  }, [words, talk.sources.length]);

  if (!available) {
    return (
      <Screen>
        <EmptyState
          title="Talking needs the Android app"
          detail="Update Audaxity on your phone to talk with it. Ask and Chat work here."
        />
      </Screen>
    );
  }

  return (
    <Screen>
      <ScrollView ref={scroll} contentContainerStyle={styles.container}>
        {error ? <ErrorBanner message={error} /> : null}
        {talk.note ? (
          <Card>
            <Text style={type.dim}>{talk.note}</Text>
          </Card>
        ) : null}

        {talk.lines.length === 0 && !talk.note ? (
          <View style={{ paddingTop: space.lg }}>
            <EmptyState
              title="Ask anything, in Hindi or English"
              detail={'“Kal maine Priya ko kya bola tha?”\n“What do I have to finish this week?”\n“Remind me to call the dentist tomorrow at 2 pm.”'}
            />
            <Text style={[type.tiny, styles.small]}>
              Your voice goes to Google to be answered. The talk is not saved.
            </Text>
          </View>
        ) : null}

        {talk.lines.map((line) => (
          <View
            key={line.id}
            style={[styles.bubble, line.who === 'you' ? styles.you : styles.it]}
          >
            <Text style={type.body}>{line.text.trim()}</Text>
          </View>
        ))}

        {talk.sources.length > 0 ? (
          <View style={{ gap: space.xs }}>
            <Text style={type.tiny}>It looked at</Text>
            {talk.sources.slice(0, 4).map((source) => (
              <Tap
                key={`${source.kind}-${source.id}`}
                disabled={!source.session_id}
                accessibilityLabel={`Open ${source.title}`}
                onPress={() =>
                  source.session_id && router.push(`/conversation/${source.session_id}`)
                }
                style={styles.source}
              >
                <Text style={[type.dim, { flex: 1 }]} numberOfLines={1}>
                  {source.title}
                </Text>
                <Text style={type.tiny}>{formatDate(source.occurred_at)}</Text>
              </Tap>
            ))}
          </View>
        ) : null}

        {talk.proposed ? (
          <NavRow
            title="Waiting for your approval"
            detail="Nothing is set until you approve it."
            onPress={() => router.push('/approvals')}
          />
        ) : null}
      </ScrollView>

      <View style={styles.dock}>
        {paused ? (
          <Text style={type.tiny}>Your recording is paused while you talk.</Text>
        ) : null}
        <View style={styles.orbWrap}>
          <Pulse active={live && speaking} color={colors.accent} size={84} />
          <Tap
            onPress={live ? stop : () => void start()}
            accessibilityRole="button"
            accessibilityLabel={live ? 'End the talk' : 'Start talking'}
            style={[styles.orb, live && { backgroundColor: colors.coral }]}
          >
            <Icon name={live ? 'call_end' : 'mic'} size={34} color={colors.onPastel} />
          </Tap>
        </View>
        <Text style={type.dim}>
          {live && speaking ? 'Speak any time to interrupt' : SAYING[talk.phase]}
        </Text>
      </View>
    </Screen>
  );
}

const styles = themed(() => StyleSheet.create({
  container: { padding: space.lg, paddingBottom: space.xl, gap: space.sm },
  small: { textAlign: 'center', marginTop: space.md },
  bubble: {
    maxWidth: '86%',
    borderRadius: radius.lg,
    paddingHorizontal: space.md,
    paddingVertical: space.sm,
  },
  you: { alignSelf: 'flex-end', backgroundColor: colors.surfaceAlt },
  it: {
    alignSelf: 'flex-start',
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.border,
  },
  source: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.sm,
    minHeight: 48,
    paddingHorizontal: space.md,
    borderRadius: radius.md,
    borderWidth: 1,
    borderColor: colors.border,
  },
  dock: {
    alignItems: 'center',
    gap: space.sm,
    padding: space.lg,
    borderTopWidth: 1,
    borderTopColor: colors.border,
  },
  orbWrap: { width: 84, height: 84, alignItems: 'center', justifyContent: 'center' },
  orb: {
    width: 84,
    height: 84,
    borderRadius: 42,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: colors.lilac,
  },
}));
