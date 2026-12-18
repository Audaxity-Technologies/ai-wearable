/**
 * A drafted follow-up, waiting to be read, changed and sent.
 *
 * Nothing is sent from here. WhatsApp or the mail app opens with the words
 * written; the user picks the person and sends. WhatsApp allows an app no
 * more than that. Neither reports whether it went, so the card asks, and
 * only a yes marks it sent.
 */

import { useState } from 'react';
import { Alert, Share, StyleSheet, TextInput } from 'react-native';

import { useEditAction } from '@/api/hooks';
import type { ActionResponse } from '@/api/types';
import { phone } from '@/../modules/phone-actions';
import { Badge, Button, Card, Quote, Row } from './components';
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
  const to = action.payload.to ?? 'them';

  async function onSend(way: 'whatsapp' | 'email' | 'other') {
    const message = text.trim();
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
      Alert.alert('Could not open sharing', String(error));
      return;
    }
    Alert.alert('Did you send it?', `Your message to ${to}.`, [
      { text: 'Not yet', style: 'cancel' },
      { text: 'Yes, sent', onPress: onSent },
    ]);
  }

  return (
    <Card>
      <Row>
        <Badge label="Message" color={colors.accent} />
      </Row>
      <Text style={[type.heading, { marginTop: space.sm }]}>{action.title}</Text>
      <TextInput
        accessibilityLabel={`Message to ${to}`}
        value={text}
        onChangeText={setText}
        multiline
        maxLength={2000}
        style={styles.input}
      />
      <Text style={[type.dim, { marginTop: space.sm }]}>{action.reason}</Text>
      <Quote text={action.source_quote} />
      <Row style={{ marginTop: space.lg }}>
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
          title="More…"
          variant="secondary"
          onPress={() => void onSend('other')}
          disabled={busy || !text.trim()}
          style={{ flex: 1 }}
        />
        <Button
          title="Skip"
          variant="danger"
          onPress={onSkip}
          disabled={busy}
          style={{ flex: 1 }}
        />
      </Row>
      <Button
        title="See the conversation"
        variant="ghost"
        onPress={onOpen}
        style={{ marginTop: space.xs }}
      />
      <FeedbackRow target="draft" targetId={action.id} />
    </Card>
  );
}

const styles = themed(() => StyleSheet.create({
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
