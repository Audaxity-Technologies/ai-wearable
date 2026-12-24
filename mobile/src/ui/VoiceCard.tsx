/**
 * Owner voice enrolment, in Settings.
 *
 * Three promises are made on this card, and all three are stated where the
 * user actually grants the permission rather than buried in a policy:
 *
 * 1. **Nobody else is enrolled behind your back.** Another person's voice is
 *    learned only when the user says who spoke a particular line, one line
 *    at a time, and it is deleted with that person. Enrolling everyone heard
 *    automatically would be a biometric database of people who never
 *    consented - Forth designed exactly that and then refused to ship it.
 * 2. **The recording is not kept.** The clips become one mathematical
 *    average and are then discarded.
 * 3. **It can be deleted, and deleted means deleted.**
 *
 * When the server has no speaker model, `verification_trustworthy` is false
 * and the card says the voiceprint is stored but unused, rather than showing
 * a confident "Enrolled ✓".
 */

import { AudioModule, RecordingPresets, useAudioRecorder } from 'expo-audio';
import { useCallback, useState } from 'react';
import { Alert, View } from 'react-native';
import { Text } from './Text';

import { useVoiceEnrol, useVoiceForget, useVoiceSample } from '../api/hooks';
import type { VoiceStatus } from '../api/types';
import { Badge, Button, Card, Row } from './components';
import { colors, radius, space, type } from './theme';

/** Backend requires three clips and 15 seconds in total. */
const CLIPS_NEEDED = 3;
const SECONDS_NEEDED = 15;

const PROMPTS = [
  'Read this out: “This is my voice. I am teaching it to Audaxity, so that it knows which promises are mine and which are not.”',
  'Say what you did this morning, as you would tell a friend. About 8 seconds.',
  'Say what you are planning for the weekend. About 8 seconds.',
];

interface Clip {
  uri: string;
  durationS: number;
}

export function VoiceCard({
  status,
  loading,
  onChanged,
}: {
  status: VoiceStatus | undefined;
  loading: boolean;
  onChanged: () => void;
}) {
  const recorder = useAudioRecorder(RecordingPresets.HIGH_QUALITY);
  const enrol = useVoiceEnrol();
  const forget = useVoiceForget();
  const sample = useVoiceSample();

  const [clips, setClips] = useState<Clip[]>([]);
  const [recording, setRecording] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [startedAt, setStartedAt] = useState<number | null>(null);

  const startClip = useCallback(async () => {
    setError(null);
    try {
      if (!(await AudioModule.requestRecordingPermissionsAsync()).granted) {
        throw new Error('Allow the microphone to record your voice.');
      }
      await recorder.prepareToRecordAsync();
      recorder.record();
      setStartedAt(Date.now());
      setRecording(true);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, [recorder]);

  const stopClip = useCallback(async () => {
    try {
      await recorder.stop();
      const uri = recorder.uri;
      const durationS = Math.max(
        1,
        Math.round((Date.now() - (startedAt ?? Date.now())) / 1000),
      );
      if (!uri) {
        // Same rule as the main recorder: no file means nothing was
        // captured, and that must be said rather than silently swallowed.
        throw new Error('The recorder produced no file. Please try again.');
      }
      if (status?.enrolled) {
        await sample.mutateAsync({ uri, durationS });
        onChanged();
      } else {
        setClips((previous) => [...previous, { uri, durationS }]);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setRecording(false);
      setStartedAt(null);
    }
  }, [recorder, startedAt, status, sample, onChanged]);

  const submit = useCallback(async () => {
    setError(null);
    try {
      await enrol.mutateAsync(clips);
      setClips([]);
      onChanged();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, [clips, enrol, onChanged]);

  const remove = useCallback(() => {
    Alert.alert(
      'Delete your voiceprint?',
      'It is removed completely. Audaxity will ask you whose each promise is, and yes in a talk will need a tap. You can set it up again at any time.',
      [
        { text: 'Cancel', style: 'cancel' },
        {
          text: 'Delete',
          style: 'destructive',
          onPress: () => {
            void (async () => {
              try {
                await forget.mutateAsync();
                onChanged();
              } catch (e) {
                setError(e instanceof Error ? e.message : String(e));
              }
            })();
          },
        },
      ],
    );
  }, [forget, onChanged]);

  const seconds = clips.reduce((sum, clip) => sum + clip.durationS, 0);
  const enough = clips.length >= CLIPS_NEEDED && seconds >= SECONDS_NEEDED;
  const enrolled = status?.enrolled === true;
  const trusted = status?.verification_trustworthy === true;
  const busy = enrol.isPending || forget.isPending || sample.isPending || recording;
  const quality = status?.quality ?? '';

  return (
    <Card>
      <Row style={{ justifyContent: 'space-between' }}>
        <Text style={type.heading}>Your voice</Text>
        <Badge
          label={
            loading
              ? 'checking'
              : !enrolled
                ? 'not set up'
                : !trusted
                  ? 'saved, not in use'
                  : quality
                    ? { strong: 'strong', fair: 'fair', weak: 'weak' }[quality]
                    : 'set up'
          }
          color={
            !enrolled
              ? colors.border
              : trusted && quality !== 'weak'
                ? colors.success
                : colors.warning
          }
        />
      </Row>

      <Text style={[type.dim, { marginTop: space.sm }]}>
        {(enrolled && status?.detail) ||
          'Lets Audaxity tell your voice from other people’s, so "I’ll send it" is filed as yours and not as someone else’s promise.'}
      </Text>

      {/* The promises, where the permission is granted. */}
      <View
        style={{
          marginTop: space.md,
          padding: space.sm,
          borderRadius: radius.sm,
          backgroundColor: colors.surfaceAlt,
        }}
      >
        <Text style={[type.tiny, { color: colors.textDim }]}>
          Nobody else is enrolled automatically. Someone’s voice is learned
          only when you say who spoke a line, and it is deleted when you delete
          that person.
        </Text>
        <Text style={[type.tiny, { color: colors.textDim, marginTop: space.xs }]}>
          The recordings are not kept. They are averaged into a single
          voiceprint and then discarded.
        </Text>
      </View>

      {enrolled && !trusted ? (
        <Text
          style={[type.tiny, { marginTop: space.sm, color: colors.warning }]}
        >
          Voice matching is not switched on yet, so this voiceprint is stored
          but never used to decide who promised something. It will stay unused
          until the matching has been tested on real recordings.
        </Text>
      ) : null}

      {enrolled ? (
        <View style={{ marginTop: space.md }}>
          <Text style={type.tiny}>
            {status?.clip_count ?? 0} clips ·{' '}
            {Math.round(status?.total_seconds ?? 0)}s · other voices known:{' '}
            {status?.others_enrolled ?? 0}
          </Text>
          {status?.advice ? (
            <Text style={[type.dim, { marginTop: space.sm }]}>{status.advice}</Text>
          ) : null}
        </View>
      ) : (
        <View style={{ marginTop: space.md }}>
          <Text style={type.body}>
            {enough
              ? 'That is enough. Save it below.'
              : PROMPTS[clips.length] ??
                `Almost there. ${Math.ceil(SECONDS_NEEDED - seconds)} more seconds: say anything, like what you had for lunch.`}
          </Text>
          <Text style={[type.tiny, { marginTop: space.xs }]}>
            {recording
              ? 'Listening. Tap Stop when you are done.'
              : `${Math.min(clips.length, CLIPS_NEEDED)} of ${CLIPS_NEEDED} done`}
          </Text>
        </View>
      )}

      {error ? (
        <Text
          style={[type.tiny, { color: colors.danger, marginTop: space.sm }]}
        >
          {error}
        </Text>
      ) : null}

      <Row style={{ marginTop: space.md, gap: space.sm, flexWrap: 'wrap' }}>
        {enrolled ? (
          <>
            {/* Another room, or a headset: each one makes it harder to
                mistake somebody else for you. */}
            <Button
              title={recording ? 'Stop' : sample.isPending ? 'Adding…' : 'Add a recording'}
              variant="secondary"
              onPress={() => void (recording ? stopClip() : startClip())}
              disabled={sample.isPending || forget.isPending}
            />
            <Button title="Delete my voice" variant="ghost" onPress={remove} disabled={busy} />
          </>
        ) : (
          <>
            {recording ? (
              <Button title="Stop" onPress={() => void stopClip()} />
            ) : enough ? null : (
              <Button
                title={clips.length === 0 ? 'Start recording' : 'Record the next one'}
                onPress={() => void startClip()}
                disabled={busy}
              />
            )}
            {enough ? (
              <Button
                title={enrol.isPending ? 'Saving…' : 'Save my voice'}
                onPress={() => void submit()}
                disabled={busy}
              />
            ) : null}
            {clips.length > 0 && !recording ? (
              <Button
                title="Start over"
                variant="ghost"
                onPress={() => setClips([])}
                disabled={busy}
              />
            ) : null}
          </>
        )}
      </Row>
    </Card>
  );
}
