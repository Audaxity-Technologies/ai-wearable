/**
 * Work with one conversation: the open questions, the decisions, a
 * follow-up draft. One-tap prompts, or any question typed in.
 *
 * Answers come from this conversation only; the general Ask tab searches
 * everything. A draft can be copied or shared from here, and is sent only by
 * the user, from their own app.
 */

import { useState } from 'react';
import { Alert, Share, StyleSheet, TextInput, View } from 'react-native';

import { useAskConversation, useAskSuggestions } from '@/api/hooks';
import { Button, Card, ErrorBanner, Row } from './components';
import { Tap } from './motion';
import { Text } from './Text';
import { colors, radius, space, type, themed } from './theme';

export function ConversationAssistant({ sessionId }: { sessionId: string }) {
  const suggestions = useAskSuggestions(sessionId);
  const ask = useAskConversation(sessionId);
  const [question, setQuestion] = useState('');

  function send(text: string) {
    const q = text.trim();
    if (!q || ask.isPending) return;
    setQuestion('');
    ask.mutate(q);
  }

  async function share(answer: string) {
    try {
      await Share.share({ message: answer });
    } catch (error) {
      Alert.alert('Could not open sharing', String(error));
    }
  }

  return (
    <Card>
      <Text style={type.heading}>Ask about this conversation</Text>
      <Row style={{ flexWrap: 'wrap', gap: space.xs, marginTop: space.sm }}>
        {(suggestions.data ?? []).map((s) => (
          <Tap
            key={s}
            accessibilityRole="button"
            accessibilityLabel={s}
            onPress={() => send(s)}
            style={styles.chip}
          >
            <Text style={type.dim}>{s}</Text>
          </Tap>
        ))}
      </Row>
      <View style={{ flexDirection: 'row', gap: space.sm, marginTop: space.sm }}>
        <TextInput
          value={question}
          onChangeText={setQuestion}
          onSubmitEditing={() => send(question)}
          maxLength={1000}
          placeholder="Or ask your own…"
          placeholderTextColor={colors.textFaint}
          returnKeyType="send"
          style={styles.input}
        />
        <Button
          title="Ask"
          variant="secondary"
          onPress={() => send(question)}
          disabled={!question.trim()}
          loading={ask.isPending}
        />
      </View>
      {ask.isError ? <ErrorBanner message={String(ask.error)} /> : null}
      {ask.data ? (
        <View style={styles.answer}>
          <Text style={type.tiny}>{ask.data.question}</Text>
          <Text selectable style={[type.body, { marginTop: space.xs }]}>
            {ask.data.answer}
          </Text>
          {ask.data.ok ? (
            <Row style={{ marginTop: space.sm }}>
              <Button
                title="Share"
                variant="ghost"
                onPress={() => void share(ask.data!.answer)}
              />
            </Row>
          ) : null}
        </View>
      ) : null}
    </Card>
  );
}

const styles = themed(() =>
  StyleSheet.create({
    chip: {
      paddingHorizontal: space.md,
      paddingVertical: space.xs,
      borderRadius: radius.md,
      backgroundColor: colors.surfaceAlt,
    },
    input: {
      flex: 1,
      color: colors.text,
      backgroundColor: colors.surfaceAlt,
      borderRadius: radius.md,
      paddingHorizontal: space.md,
      fontSize: 15,
    },
    answer: {
      marginTop: space.md,
      padding: space.md,
      borderRadius: radius.md,
      backgroundColor: colors.surfaceAlt,
    },
  }),
);
