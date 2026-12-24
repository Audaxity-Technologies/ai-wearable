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

import { phone } from '@/../modules/phone-actions';
import { useAskConversation, useAskSuggestions } from '@/api/hooks';
import { Button, Card, ErrorBanner, Row } from './components';
import { Tap } from './motion';
import { Text } from './Text';
import { colors, radius, space, type, themed } from './theme';

/** Something meant for another person, rather than an answer for the user. */
function isDraft(question: string): boolean {
  return /\b(draft|write|likho?)\b/i.test(question);
}

/** The model often opens an email with its subject line; that belongs in
 *  the subject box, not in the message. */
function emailParts(answer: string): [string, string] {
  const match = /^\s*subject\s*:\s*(.+)\r?\n+([\s\S]+)$/i.exec(answer);
  return match ? [match[1].trim(), match[2].trim()] : ['Following up', answer];
}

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

  /** WhatsApp or mail opens with the words written; the user picks the
   *  person and sends. Falls back to the phone's own list of apps. */
  async function open(way: 'whatsapp' | 'email' | 'other', answer: string) {
    try {
      const opened =
        way === 'whatsapp'
          ? phone?.openWhatsApp(answer)
          : way === 'email'
            ? phone?.openEmail(...emailParts(answer))
            : false;
      if (!opened) await Share.share({ message: answer });
    } catch (error) {
      Alert.alert('Could not open sharing', String(error));
    }
  }

  return (
    <Card>
      <Text style={type.heading}>Ask about this conversation</Text>
      <View style={styles.chips}>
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
      </View>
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
            <Row style={{ marginTop: space.sm, flexWrap: 'wrap' }}>
              {phone && isDraft(ask.data.question) ? (
                <>
                  <Button title="WhatsApp" onPress={() => void open('whatsapp', ask.data!.answer)} />
                  <Button
                    title="Email"
                    variant="secondary"
                    onPress={() => void open('email', ask.data!.answer)}
                  />
                </>
              ) : null}
              <Button
                title={phone && isDraft(ask.data.question) ? 'More' : 'Share'}
                variant="ghost"
                onPress={() => void open('other', ask.data!.answer)}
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
    chips: { flexDirection: 'row', flexWrap: 'wrap', gap: space.xs, marginTop: space.sm },
    chip: {
      maxWidth: '100%',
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
