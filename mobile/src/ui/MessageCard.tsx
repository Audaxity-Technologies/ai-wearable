/**
 * A drafted follow-up, waiting to be read, changed and sent.
 *
 * Nothing is sent from here. WhatsApp or the mail app opens with the words
 * written; the user picks the person and sends. WhatsApp allows an app no
 * more than that. Neither reports whether it went, so the card asks, and
 * only a yes marks it sent.
 */

import { useState } from 'react';
import { Share, StyleSheet, TextInput, View } from 'react-native';

import { useEditAction } from '@/api/hooks';
import type { ActionResponse } from '@/api/types';
import { phone } from '@/../modules/phone-actions';
import { ActionHead, ConfirmDrop, Why } from './actionCard';
import { Button, Card, ErrorBanner, Row } from './components';
import { FeedbackRow } from './FeedbackRow';
import { Text } from './Text';
import { colors, radius, space, type, themed } from './theme';

export function MessageCard({
  action,
  busy,
  onSent,
  onSkip,
  onOpen,
}: {
  action: ActionResponse;
  busy: boolean;
  onSent: () => void;
  onSkip: () => void;
  onOpen: () => void;
}) {
  const edit = useEditAction();
  const [text, setText] = useState(action.payload.message ?? '');
  const to = action.payload.to ?? 'them'; // Nobody named: a message to suggest another time.
  const [asking, setAsking] = useState(false);
  const [dropping, setDropping] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  async function onSend(way: 'whatsapp' | 'email' | 'other') {
    const message = text.trim();
    setProblem(null);
    try {
      // Saved first, so what is recorded is what was actually sent.
      if (message !== action.payload.message) {
        await edit.mutateAsync({ id: action.id, patch: { message } });
      }
      const opened =
        way === 'whatsapp'
          ? phone?.openWhatsApp(message)
          : way === 'email'
            ? phone?.openEmail('Following up', message)
            : false;
      // Not installed, or "More": the phone's own list of apps.
      if (!opened) {
        const result = await Share.share({ message });
        if (result.action === Share.dismissedAction) return;
      }
    } catch (error) {
      setProblem(String(error));
      return;
    }
    // Neither app reports back, so the card asks.
    setAsking(true);
  }

  return (
    <Card>
      <ActionHead icon="chat" tint={colors.pink} label="Message to send" title={action.title} />
      <TextInput
        accessibilityLabel={`Message to ${to}`}
        value={text}
        onChangeText={setText}
        multiline
        maxLength={2000}
        style={styles.input}
      />
      <Text style={[type.tiny, { marginTop: space.xs }]}>
        You can edit this. Nothing is sent until you send it yourself.
      </Text>
      {problem ? (
        <View style={{ marginTop: space.md }}>
          <ErrorBanner message={problem} />
        </View>
      ) : null}

      <Why reason={action.reason} quote={action.source_quote} onOpen={onOpen} />

      {asking ? (
        <View style={styles.asking}>
          <Text style={[type.body, { fontWeight: '600' }]}>Did you send it?</Text>
          <Row>
            <Button title="Not yet" variant="secondary" onPress={() => setAsking(false)} style={{ flex: 1 }} />
            <Button title="Yes, sent" loading={busy} onPress={onSent} style={{ flex: 1 }} />
          </Row>
        </View>
      ) : dropping ? (
        <ConfirmDrop
          question="Skip this message? It will not be suggested again."
          yes="Skip it"
          busy={busy}
          onYes={onSkip}
          onNo={() => setDropping(false)}
        />
      ) : (
        <>
          <Row style={{ marginTop: space.md }}>
            <Button
              title="WhatsApp"
              onPress={() => void onSend('whatsapp')}
              loading={busy || edit.isPending}
              disabled={!text.trim()}
              style={{ flex: 1 }}
            />
            <Button
              title="Email"
              variant="secondary"
              onPress={() => void onSend('email')}
              disabled={busy || !text.trim()}
              style={{ flex: 1 }}
            />
          </Row>
          <Row style={{ marginTop: space.sm }}>
            <Button
              title="Another app"
              variant="secondary"
              onPress={() => void onSend('other')}
              disabled={busy || !text.trim()}
              style={{ flex: 1 }}
            />
            <Button
              title="Skip"
              variant="ghost"
              onPress={() => setDropping(true)}
              disabled={busy}
              style={{ flex: 1 }}
            />
          </Row>
        </>
      )}
      <FeedbackRow target="draft" targetId={action.id} />
    </Card>
  );
}

const styles = themed(() => StyleSheet.create({
  asking: {
    marginTop: space.md,
    padding: space.md,
    gap: space.md,
    borderRadius: radius.md,
    backgroundColor: colors.accentSoft,
  },
  input: {
    color: colors.text,
    backgroundColor: colors.surfaceAlt,
    borderRadius: radius.md,
    padding: space.md,
    marginTop: space.md,
    fontSize: 16,
    lineHeight: 22,
    textAlignVertical: 'top',
  },
}));
