/**
 * Ask.
 *
 * The answer always travels with its sources. When the backend has nothing
 * relevant it says so and returns `grounded: false` — the app shows that
 * plainly rather than dressing an empty answer up as a result.
 *
 * A question can be asked aloud (tap the mic, ask, tap again). What was
 * heard is shown above the answer, so a misheard question is visible, and
 * a spoken question gets a spoken answer. Any answer can be listened to.
 */

import {
  AudioModule,
  RecordingPresets,
  useAudioRecorder,
} from 'expo-audio';
import { useRouter } from 'expo-router';
import { useState } from 'react';
import {
  KeyboardAvoidingView,
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  TextInput,
  View,
} from 'react-native';
import { Text } from '@/ui/Text';

import { useAsk, useAskByVoice } from '@/api/hooks';
import type { AskResult } from '@/api/types';
import { useSpokenAnswer, type SpeakingState } from '@/recording/useSpokenAnswer';
import {
  Badge,
  Button,
  Card,
  EmptyState,
  ErrorBanner,
  Quote,
  Row,
  Screen,
} from '@/ui/components';
import { FeedbackRow } from '@/ui/FeedbackRow';
import { colors, formatDate, radius, space, type, themed } from '@/ui/theme';

const SUGGESTIONS = [
  'What did I promise this week?',
  'What is still pending?',
  'Kal maine kya promise kiya tha?',
  'Is hafte kya pending hai?',
];

export default function AskScreen() {
  const [question, setQuestion] = useState('');
  const [result, setResult] = useState<AskResult | null>(null);
  const [heard, setHeard] = useState<string | null>(null);
  const [listening, setListening] = useState(false);
  const [micError, setMicError] = useState<string | null>(null);
  const ask = useAsk();
  const askByVoice = useAskByVoice();
  const voice = useSpokenAnswer();
  const recorder = useAudioRecorder(RecordingPresets.HIGH_QUALITY);
  const router = useRouter();
  const busy = ask.isPending || askByVoice.isPending;

  async function submit(text: string) {
    const trimmed = text.trim();
    if (!trimmed) return;
    voice.stop();
    setQuestion(trimmed);
    setHeard(null);
    try {
      setResult(await ask.mutateAsync(trimmed));
    } catch {
      setResult(null);
    }
  }

  async function toggleMic() {
    setMicError(null);
    if (!listening) {
      voice.stop();
      const permission = await AudioModule.requestRecordingPermissionsAsync();
      if (!permission.granted) {
        setMicError('Allow the microphone to ask by voice.');
        return;
      }
      try {
        await recorder.prepareToRecordAsync();
        recorder.record();
        setListening(true);
      } catch {
        // Most often the always-on recording holds the microphone.
        setMicError(
          'The microphone is busy - if your recording is on, type the question instead.',
        );
      }
      return;
    }
    setListening(false);
    try {
      await recorder.stop();
    } catch {
      // Stopping a recorder that already stopped is fine.
    }
    const uri = recorder.uri;
    if (!uri) {
      setMicError('Nothing was recorded. Please try again.');
      return;
    }
    try {
      const spoken = await askByVoice.mutateAsync(uri);
      setHeard(spoken.transcript);
      setQuestion('');
      setResult(spoken.result);
      // Asked aloud, answered aloud.
      void voice.speak(spoken.result.speech_parts ?? []);
    } catch (e) {
      setResult(null);
      setMicError(e instanceof Error ? e.message : String(e));
    }
  }

  return (
    <Screen>
      <KeyboardAvoidingView
        style={{ flex: 1 }}
        behavior={Platform.OS === 'ios' ? 'padding' : undefined}
      >
        <ScrollView contentContainerStyle={styles.container}>
          {ask.isError ? <ErrorBanner message={String(ask.error)} /> : null}
          {micError ? <ErrorBanner message={micError} /> : null}

          <Card>
            <Text style={type.heading}>Talk it through</Text>
            <Text style={[type.dim, { marginTop: space.xs }]}>
              A live conversation, in Hindi or English. Speak, listen, cut in.
            </Text>
            <Button
              title="Start talking"
              onPress={() => {
                voice.stop();
                router.push('/talk');
              }}
              style={{ marginTop: space.md }}
            />
          </Card>

          {/* This screen answers one question at a time. Most real
              recall is a narrowing - "what did Pulkit say", then "and
              last week" - which needs the search to remember what the
              last question found. */}
          <Card>
            <Row style={{ justifyContent: 'space-between' }}>
              <Text style={type.heading}>Follow-up questions</Text>
            </Row>
            <Text style={[type.dim, { marginTop: space.xs }]}>
              Ask, then narrow it: each question keeps the people, days and
              places the last one found, so you never repeat yourself.
            </Text>
            <Button
              title="Open chat"
              variant="secondary"
              onPress={() => router.push('/chat')}
              style={{ marginTop: space.md }}
            />
          </Card>

          {!result && !busy && !listening ? (
            <>
              <EmptyState
                title="Ask about your conversations"
                detail="Answers come only from what you actually recorded, and always cite their sources."
              />
              <View style={{ gap: space.sm }}>
                {SUGGESTIONS.map((s) => (
                  <Pressable
                    key={s}
                    onPress={() => void submit(s)}
                    style={styles.suggestion}
                  >
                    <Text style={type.body}>{s}</Text>
                  </Pressable>
                ))}
              </View>
            </>
          ) : null}

          {listening ? (
            <Card>
              <Text style={type.dim}>Listening… tap Done when you have asked.</Text>
            </Card>
          ) : null}

          {busy ? (
            <Card>
              <Text style={type.dim}>
                {askByVoice.isPending
                  ? 'Hearing your question…'
                  : 'Searching your conversations…'}
              </Text>
            </Card>
          ) : null}

          {result ? (
            <Answer
              result={result}
              heard={heard}
              router={router}
              speaking={voice.state}
              onListen={() => void voice.speak(result.speech_parts ?? [])}
              onStop={voice.stop}
            />
          ) : null}
        </ScrollView>

        <View style={styles.composer}>
          <TextInput
            value={question}
            onChangeText={setQuestion}
            placeholder="Ask anything about your week…"
            placeholderTextColor={colors.textFaint}
            style={styles.input}
            multiline
            onSubmitEditing={() => void submit(question)}
            returnKeyType="send"
          />
          {question.trim() ? (
            <Button
              title="Ask"
              onPress={() => void submit(question)}
              loading={ask.isPending}
            />
          ) : (
            <Button
              title={listening ? 'Done' : 'Speak'}
              variant={listening ? 'danger' : 'secondary'}
              onPress={() => void toggleMic()}
              loading={askByVoice.isPending}
              disabled={ask.isPending}
            />
          )}
        </View>
      </KeyboardAvoidingView>
    </Screen>
  );
}

function Answer({
  result,
  heard,
  router,
  speaking,
  onListen,
  onStop,
}: {
  result: AskResult;
  heard: string | null;
  router: ReturnType<typeof useRouter>;
  speaking: SpeakingState;
  onListen: () => void;
  onStop: () => void;
}) {
  const canSpeak = (result.speech_parts?.length ?? 0) > 0;
  return (
    <>
      <Card>
        <Text style={type.dim}>
          {heard ? `Heard: “${heard}”` : result.question}
        </Text>
        <Text style={[type.body, { marginTop: space.md, fontSize: 16 }]}>
          {result.answer}
        </Text>

        <Row style={{ marginTop: space.md, flexWrap: 'wrap' }}>
          {result.no_precedent ? (
            <Badge label="no precedent" color={colors.warning} />
          ) : !result.grounded ? (
            <Badge label="nothing found" color={colors.warning} />
          ) : !result.confident ? (
            <Badge label="uncertain" color={colors.warning} />
          ) : result.mode === 'advice' ? (
            <Badge label="from your experience" color={colors.success} />
          ) : (
            <Badge label="from your conversations" color={colors.success} />
          )}
          {result.degraded ? (
            <Badge label="partial" color={colors.danger} />
          ) : null}
        </Row>

        {canSpeak ? (
          <Row style={{ marginTop: space.sm, alignItems: 'center' }}>
            {speaking === 'speaking' || speaking === 'preparing' ? (
              <Button
                title={speaking === 'preparing' ? 'Preparing voice…' : 'Stop'}
                variant="secondary"
                onPress={onStop}
              />
            ) : (
              <Button title="Listen" variant="secondary" onPress={onListen} />
            )}
            {speaking === 'unavailable' ? (
              <Text style={[type.tiny, { marginLeft: space.sm }]}>
                The voice is unavailable just now.
              </Text>
            ) : null}
          </Row>
        ) : null}

        {!result.grounded && result.retrieved_count === 0 ? (
          <Text style={[type.tiny, { marginTop: space.sm }]}>
            Nothing in your recordings matched, so no answer was generated.
          </Text>
        ) : (
          // Keyed, so a rating never carries over to the next answer.
          <FeedbackRow key={`${result.question}|${result.answer}`} target="answer" />
        )}
      </Card>

      {result.sources.length > 0 ? (
        <>
          <Text style={[type.dim, { marginVertical: space.sm }]}>
            Based on {result.sources.length} source
            {result.sources.length === 1 ? '' : 's'}
          </Text>
          {result.sources.map((source) => (
            <Pressable
              key={`${source.kind}-${source.id}`}
              disabled={!source.session_id}
              onPress={() =>
                source.session_id &&
                router.push(`/conversation/${source.session_id}`)
              }
            >
              <Card>
                <Row style={{ justifyContent: 'space-between' }}>
                  <Badge label={source.kind} color={colors.accent} />
                  <Text style={type.tiny}>
                    {formatDate(source.occurred_at)}
                  </Text>
                </Row>
                <Text style={[type.body, { marginTop: space.xs }]}>
                  {source.title}
                </Text>
                {source.quotes.slice(0, 2).map((quote, index) => (
                  <Quote key={index} text={quote} />
                ))}
              </Card>
            </Pressable>
          ))}
        </>
      ) : null}
    </>
  );
}

const styles = themed(() => StyleSheet.create({
  container: { padding: space.lg, paddingBottom: space.xl, gap: space.sm },
  suggestion: {
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: radius.md,
    padding: space.md,
  },
  composer: {
    flexDirection: 'row',
    gap: space.sm,
    padding: space.md,
    borderTopWidth: 1,
    borderTopColor: colors.border,
    backgroundColor: colors.surface,
    alignItems: 'flex-end',
  },
  input: {
    flex: 1,
    color: colors.text,
    backgroundColor: colors.surfaceAlt,
    borderRadius: radius.md,
    paddingHorizontal: space.md,
    paddingVertical: space.md,
    maxHeight: 110,
    fontSize: 15,
  },
}));
