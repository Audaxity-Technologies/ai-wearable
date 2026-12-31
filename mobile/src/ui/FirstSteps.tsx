/**
 * The first four things to do, on Home, until they are done.
 *
 * People learn an app by using it, not by reading about it. Each step is the
 * real thing on the real screen, and is ticked by what happened: a voice the
 * server knows, a talk that exists, an answer that was given. Together they
 * are one full round of what Audaxity is for: say it, check it, find it again.
 */

import { type Href, useRouter } from 'expo-router';
import { StyleSheet, View } from 'react-native';

import { usePendingActions, useVoiceStatus } from '@/api/hooks';
import type { SessionSummary } from '@/api/types';
import { useSettings } from '@/store/settings';
import { Button, Row } from './components';
import { Icon } from './Icon';
import { Tap } from './motion';
import { Text } from './Text';
import { alpha, colors, font, radius, space, themed, type } from './theme';

/** Two promises with days in them, so there is always something to find. */
export const PRACTICE =
  'I need to call the dentist tomorrow at five in the evening, and I will send Pulkit the budget on Friday.';

interface Step {
  title: string;
  detail: string;
  done: boolean;
  action: string;
  go: () => void;
}

export function FirstSteps({
  sessions,
  onRecord,
}: {
  sessions: SessionSummary[];
  onRecord: () => void;
}) {
  const router = useRouter();
  const { tried, set } = useSettings();
  const voice = useVoiceStatus();
  const pending = usePendingActions();
  const open = (href: Href) => () => router.push(href);

  const newest = sessions[0];
  const reading = !!newest && !['ready', 'analyzed', 'failed'].includes(newest.status);
  const waiting = pending.data?.actions.length ?? 0;

  const steps: Step[] = [
    {
      title: 'Teach it your voice',
      detail: 'Half a minute. Then it knows which promises are yours and which are someone else’s.',
      done: voice.data?.enrolled === true,
      action: 'Set up my voice',
      go: open('/voice'),
    },
    {
      title: 'Record one short talk',
      detail: `Any real conversation will do. On your own? Say: “${PRACTICE}”`,
      done: sessions.length > 0,
      action: 'Start recording',
      go: onRecord,
    },
    {
      title: 'Say yes or no to what it found',
      detail: waiting
        ? 'It wants to remind you about something. Nothing happens until you say yes.'
        : reading
          ? 'It is still reading your talk. This takes a few minutes, and you can close the app.'
          : 'Reminders it suggests wait in Approvals, the last button at the bottom. Nothing is waiting right now.',
      done: tried.includes('answered'),
      action: 'Open Approvals',
      go: open('/approvals'),
    },
    {
      title: 'Ask it something',
      detail: 'Try “What do I have to do this week?” It answers from what you said, and shows the words.',
      done: tried.includes('asked'),
      action: 'Try this question',
      go: open({
        pathname: '/ask',
        params: { mode: 'ask', open: '1', q: 'What do I have to do this week?' },
      } as unknown as Href),
    },
  ];
  // Until the server has answered, a done step would be drawn as still to do.
  if (voice.isLoading) return null;

  const finished = steps.filter((step) => step.done).length;
  const now = steps.findIndex((step) => !step.done);
  const close = () => void set({ guide: false });

  if (now === -1) {
    return (
      <View style={styles.card}>
        <Text style={styles.title} accessibilityRole="header">
          You know how it works
        </Text>
        <Text style={[type.dim, styles.dim]}>
          Record, check, ask: that is all of it. The question mark at the top of Home explains the rest.
        </Text>
        <Row style={{ gap: space.sm, marginTop: space.md }}>
          <Button
            title="What else can it do?"
            onPress={() => {
              close();
              router.push('/help');
            }}
            style={{ flex: 1 }}
          />
          <Tap onPress={close} accessibilityLabel="Done" style={styles.hide}>
            <Text style={styles.stepTitle}>Done</Text>
          </Tap>
        </Row>
      </View>
    );
  }

  return (
    <View style={styles.card}>
      <Row style={{ justifyContent: 'space-between' }}>
        <Text style={[styles.title, { flex: 1 }]} accessibilityRole="header">
          Learn it in 4 steps
        </Text>
        <Text style={[type.tiny, styles.dim]}>{finished} of 4 done</Text>
      </Row>
      {steps.map((step, index) => {
        const current = index === now;
        return (
          <View key={step.title} style={[styles.step, current && styles.current]}>
            <Tap
              onPress={step.go}
              disabled={step.done || current}
              accessibilityLabel={`Step ${index + 1}. ${step.title}. ${step.done ? 'Done' : 'To do'}`}
              style={styles.line}
            >
              <View style={[styles.number, step.done && styles.ticked]}>
                {step.done ? (
                  <Icon name="check" size={16} color={colors.mint} />
                ) : (
                  <Text style={styles.numberText}>{index + 1}</Text>
                )}
              </View>
              <Text style={[styles.stepTitle, { flex: 1 }, step.done && styles.dim]}>{step.title}</Text>
            </Tap>
            {current ? (
              <View style={styles.more}>
                <Text style={[type.dim, styles.dim]}>{step.detail}</Text>
                <Button title={step.action} onPress={step.go} />
              </View>
            ) : null}
          </View>
        );
      })}
      <Tap onPress={close} accessibilityLabel="Hide these steps" style={styles.hide}>
        <Text style={[type.tiny, styles.dim]}>Hide these steps</Text>
      </Tap>
    </View>
  );
}

const styles = themed(() =>
  StyleSheet.create({
    card: { backgroundColor: colors.mint, borderRadius: radius.lg, padding: space.lg, gap: space.xs },
    title: { fontFamily: font.displayMedium, fontSize: 20, color: colors.onPastel },
    dim: { color: alpha(colors.onPastel, 0.78) },
    step: { borderRadius: radius.md },
    current: { backgroundColor: alpha('#FFFFFF', 0.45), paddingHorizontal: space.md, marginVertical: space.xs },
    line: { flexDirection: 'row', alignItems: 'center', gap: space.md, minHeight: 44 },
    number: {
      width: 26,
      height: 26,
      borderRadius: 13,
      borderWidth: 1.5,
      borderColor: colors.onPastel,
      alignItems: 'center',
      justifyContent: 'center',
    },
    ticked: { backgroundColor: colors.onPastel },
    numberText: { fontSize: 13, fontWeight: '700', color: colors.onPastel },
    stepTitle: { fontSize: 15, fontWeight: '600', color: colors.onPastel },
    more: { gap: space.md, paddingBottom: space.md },
    hide: { alignSelf: 'center', minHeight: 44, justifyContent: 'center', paddingHorizontal: space.lg },
  }),
);
