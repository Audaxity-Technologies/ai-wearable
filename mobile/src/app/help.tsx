/**
 * How to use Audaxity: each thing in a few plain steps, and a button that
 * goes and does it. One tap from Home, always.
 */

import { type Href, useRouter } from 'expo-router';
import { useState } from 'react';
import { ScrollView, StyleSheet, View } from 'react-native';

import { useSettings } from '@/store/settings';
import { Button, Card, Screen } from '@/ui/components';
import { Icon, type IconName } from '@/ui/Icon';
import { Tap } from '@/ui/motion';
import { Text } from '@/ui/Text';
import { colors, font, radius, space, themed, type } from '@/ui/theme';

type Tint = 'coral' | 'butter' | 'mint' | 'pink' | 'sky' | 'lilac' | 'peach';

const TOPICS: {
  icon: IconName;
  tint: Tint;
  title: string;
  steps: string[];
  action: string;
  href: Href;
}[] = [
  {
    icon: 'mic',
    tint: 'coral',
    title: 'Record a talk',
    steps: [
      'Tell the people with you that you are recording.',
      'Tap the big round button on Home. You can lock the phone; it keeps going.',
      'Tap it again to stop, or use the notification. The summary is ready a few minutes later.',
    ],
    action: 'Go to Home',
    href: '/',
  },
  {
    icon: 'inbox',
    tint: 'butter',
    title: 'Say yes or no to reminders',
    steps: [
      'When someone says “call me on Monday”, Audaxity suggests a reminder. It waits in Approvals.',
      'Approve it and your phone sets it. Reject it and it is gone. Change lets you pick another time first.',
      'Hands full? Tap “Go through them by voice” and just answer.',
    ],
    action: 'Open Approvals',
    href: '/approvals',
  },
  {
    icon: 'task_alt',
    tint: 'mint',
    title: 'See who has to do what',
    steps: [
      'Mine is what you have to do. Others is what people told you they would do.',
      'If it asks “Is this yours?”, it could not tell. One tap settles it.',
      'Tap the circle when something is done.',
    ],
    action: 'Open Tasks',
    href: '/tasks',
  },
  {
    icon: 'calendar_month',
    tint: 'sky',
    title: 'See your day, and where the gaps are',
    steps: [
      'Tasks, then Plan, lays your calendar and tasks along each day. Tap a gap to put something in it.',
      'A gap means nothing is booked that Audaxity knows of. What is in your calendar stays on this phone. If you ask aloud, only the busy times are used to answer, never the names.',
      'Ask or Talk: “Am I free Thursday at 4?” answers from the same plan, in English or Hindi.',
      'If a new reminder overlaps something, it says so before you approve, and offers other times. It can also write the message asking someone to move it. You send it.',
    ],
    action: 'Open the plan',
    href: '/tasks?view=plan',
  },
  {
    icon: 'auto_awesome',
    tint: 'pink',
    title: 'Ask about anything you said',
    steps: [
      'Ask as you would ask a friend: “What did I promise Manan?”',
      'Every answer shows the words it came from. Tap them to open that talk.',
      'Prefer to speak? Start talking has a real conversation with you.',
    ],
    action: 'Ask something',
    href: '/ask?mode=ask&open=1',
  },
  {
    icon: 'record_voice_over',
    tint: 'lilac',
    title: 'Teach it who is speaking',
    steps: [
      'Set up your own voice once, so your promises are filed as yours.',
      'In a talk, tap a line and choose who said it. Every line in that voice changes with it.',
      'Someone new? Add them under Who was here first.',
    ],
    action: 'Set up my voice',
    href: '/voice',
  },
  {
    icon: 'ios_share',
    tint: 'sky',
    title: 'Send notes to someone',
    steps: [
      'Open a talk and scroll to the notes.',
      'Share PDF sends all of it, however long. Copy puts it where you can paste it.',
    ],
    action: 'See my talks',
    href: '/conversations',
  },
  {
    icon: 'call',
    tint: 'peach',
    title: 'Phone calls',
    steps: [
      'Android lets only your phone’s own dialer record calls, so turn that on in the dialer.',
      'Audaxity then picks up each new recording and treats it like any other talk.',
    ],
    action: 'Set up phone calls',
    href: '/calls',
  },
  {
    icon: 'person',
    tint: 'lilac',
    title: 'See your year, and share your card',
    steps: [
      'Tap your letter at the top of Home to open your profile.',
      'Each square is a day. Tap one to see what happened, and open it.',
      'Share my card sends a picture with your name and totals. Never what was said, or who you talked to.',
    ],
    action: 'Open your profile',
    href: '/you',
  },
  {
    icon: 'lock',
    tint: 'mint',
    title: 'Keep it private',
    steps: [
      'Set a PIN, so someone holding your phone cannot read anything here.',
      'Make one talk private and it stays out of search, answers and tasks.',
      'Delete a talk and its audio, words and tasks go with it.',
    ],
    action: 'Open Privacy lock',
    href: '/privacy',
  },
];

const TROUBLE: [string, string][] = [
  ['Nothing appears after I record', 'Give it a few minutes. Without internet it waits on the phone and is sent later.'],
  ['It found nothing to do', 'It only keeps what someone meant to do. A chat with no plans in it has no tasks.'],
  ['It got something wrong', 'Remove the task, or tap the line in the talk and say who said it. Tap thumbs down on a poor answer and say why.'],
];

export default function Help() {
  const router = useRouter();
  const set = useSettings((s) => s.set);
  const [open, setOpen] = useState<string | null>(null);
  return (
    <Screen>
      <ScrollView contentContainerStyle={styles.page}>
        <Text style={type.body}>Record, check, ask. Tap anything to see how.</Text>
        {TOPICS.map((topic) => {
          const shown = open === topic.title;
          return (
            <View key={topic.title} style={styles.topic}>
              <Tap
                onPress={() => setOpen(shown ? null : topic.title)}
                accessibilityLabel={topic.title}
                accessibilityState={{ expanded: shown }}
                style={styles.head}
              >
                <View style={[styles.icon, { backgroundColor: colors[topic.tint] }]}>
                  <Icon name={topic.icon} size={20} color={colors.onPastel} />
                </View>
                <Text style={styles.title}>{topic.title}</Text>
                <Icon name={shown ? 'expand_less' : 'expand_more'} size={22} color={colors.textDim} />
              </Tap>
              {shown ? (
                <View style={styles.steps}>
                  {topic.steps.map((step, index) => (
                    <View key={step} style={styles.step}>
                      <Text style={styles.number}>{index + 1}</Text>
                      <Text style={[type.body, { flex: 1 }]}>{step}</Text>
                    </View>
                  ))}
                  <Button
                    title={topic.action}
                    variant="secondary"
                    onPress={() => router.push(topic.href)}
                    style={{ marginTop: space.sm }}
                  />
                </View>
              ) : null}
            </View>
          );
        })}

        <Card>
          <Text style={type.heading}>If something looks wrong</Text>
          {TROUBLE.map(([problem, answer]) => (
            <View key={problem} style={{ marginTop: space.md }}>
              <Text style={[type.body, { fontWeight: '600' }]}>{problem}</Text>
              <Text style={[type.dim, { marginTop: 2 }]}>{answer}</Text>
            </View>
          ))}
        </Card>

        <Button
          title="Show me the first steps again"
          variant="ghost"
          onPress={() => {
            void set({ guide: true, tried: [] });
            router.push('/welcome');
          }}
        />
      </ScrollView>
    </Screen>
  );
}

const styles = themed(() =>
  StyleSheet.create({
    page: { padding: space.lg, gap: space.sm, paddingBottom: space.xxl },
    topic: { backgroundColor: colors.surface, borderRadius: radius.lg, paddingHorizontal: space.lg },
    head: { flexDirection: 'row', alignItems: 'center', gap: space.md, minHeight: 64 },
    icon: { width: 38, height: 38, borderRadius: 12, alignItems: 'center', justifyContent: 'center' },
    title: { flex: 1, fontFamily: font.displayMedium, fontSize: 16, color: colors.text },
    steps: { gap: space.md, paddingBottom: space.lg },
    step: { flexDirection: 'row', gap: space.md },
    number: { width: 18, fontWeight: '700', fontSize: 15, lineHeight: 22, color: colors.textDim, textAlign: 'center' },
  }),
);
