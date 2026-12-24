/**
 * "How would you feel if you could no longer use Audaxity?"
 *
 * Asked once, after five days of use. The share answering "very
 * disappointed" is the clearest early sign that the app does a job people
 * rely on; 40% is the usual bar. One tap, no follow-up questions, and it
 * disappears for good once answered.
 */

import { StyleSheet, View } from 'react-native';

import { useAnswerSurvey, useSurvey } from '@/api/hooks';
import { Tap } from './motion';
import { Text } from './Text';
import { colors, radius, space, themed, type } from './theme';

const CHOICES = [
  { answer: 'very', label: 'Very disappointed' },
  { answer: 'somewhat', label: 'Somewhat disappointed' },
  { answer: 'not', label: 'Not disappointed' },
] as const;

export function SurveyCard() {
  const survey = useSurvey();
  const answer = useAnswerSurvey();
  if (answer.isSuccess) {
    return (
      <View style={styles.card}>
        <Text style={[type.body, { color: colors.onPastel }]}>Thank you. That helps a lot.</Text>
      </View>
    );
  }
  if (!survey.data?.due) return null;
  return (
    <View style={styles.card}>
      <Text style={[type.body, styles.question]}>
        How would you feel if you could no longer use Audaxity?
      </Text>
      {CHOICES.map((choice) => (
        <Tap
          key={choice.answer}
          onPress={() => answer.mutate(choice.answer)}
          disabled={answer.isPending}
          style={styles.choice}
        >
          <Text style={[type.body, { color: colors.onPastel }]}>{choice.label}</Text>
        </Tap>
      ))}
    </View>
  );
}

const styles = themed(() =>
  StyleSheet.create({
    card: {
      backgroundColor: colors.lilac,
      borderRadius: radius.lg,
      padding: space.lg,
      gap: space.sm,
    },
    question: { color: colors.onPastel, fontWeight: '600', marginBottom: space.xs },
    choice: {
      minHeight: 44,
      justifyContent: 'center',
      paddingHorizontal: space.md,
      borderRadius: radius.md,
      backgroundColor: 'rgba(255,255,255,0.45)',
    },
  }),
);
