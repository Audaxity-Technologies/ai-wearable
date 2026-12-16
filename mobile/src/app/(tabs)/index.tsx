/**
 * Record.
 *
 * Privacy is a UI requirement here, not a setting: while recording, the screen
 * says so unmistakably and a single tap stops it. The brief is explicit that
 * recording must be deliberate and visible, and that has to be true of the
 * phone before it can be true of the band.
 */

import { useRouter } from 'expo-router';
import { useEffect, useState } from 'react';
import { Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { useApi, useHealth } from '@/api/hooks';
import { obtainPushToken, registerDevice } from '@/notifications/push';
import { useRecorder } from '@/recording/useRecorder';
import { useSettings } from '@/store/settings';
import { useWakeStore } from '@/store/wake';
import {
  Badge,
  Button,
  Card,
  ErrorBanner,
  NavRow,
  Row,
  Screen,
} from '@/ui/components';
import { colors, formatDuration, radius, space, type } from '@/ui/theme';

export default function RecordScreen() {
  const api = useApi();
  const router = useRouter();
  const insets = useSafeAreaInsets();
  const baseUrl = useSettings((s) => s.baseUrl);
  const segmentSeconds = useSettings((s) => s.segmentSeconds);
  const deviceId = useSettings((s) => s.deviceId);
  const health = useHealth();
  const { status, start, stop, flush } = useRecorder(api);
  const [lastSession, setLastSession] = useState<string | null>(null);
  const wakeReason = useWakeStore((s) => s.reason);
  const clearWake = useWakeStore((s) => s.clear);

  const recording = status.state === 'recording';
  const busy = status.state === 'starting' || status.state === 'stopping';

  // Try to drain the outbox whenever the server becomes reachable again.
  useEffect(() => {
    if (health.isSuccess) void flush();
  }, [health.isSuccess, flush]);

  // Register for notifications once, after a successful connection. Failure
  // is not fatal: notifications are a convenience, not a requirement.
  useEffect(() => {
    if (!api || !health.isSuccess) return;
    let cancelled = false;
    void (async () => {
      const registration = await obtainPushToken();
      if (cancelled) return;
      try {
        await registerDevice(api, deviceId, registration.token);
      } catch {
        // The app works fine without push; nothing to surface here.
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [api, health.isSuccess, deviceId]);

  useEffect(() => {
    if (recording && wakeReason) clearWake();
  }, [recording, wakeReason, clearWake]);

  async function onStop() {
    const sessionId = await stop();
    if (sessionId) setLastSession(sessionId);
  }

  if (!baseUrl) {
    return (
      <Screen>
        <ScrollView contentContainerStyle={styles.container}>
          <Card>
            <Text style={type.heading}>Connect to your backend</Text>
            <Text style={[type.dim, { marginTop: space.sm }]}>
              This app talks to the Audaxity backend running on your machine.
              A phone cannot reach &ldquo;localhost&rdquo;, so you need the
              laptop&rsquo;s address on your Wi-Fi — something like
              http://192.168.1.20:8000.
            </Text>
            <Button
              title="Open settings"
              onPress={() => router.push('/settings')}
              style={{ marginTop: space.lg }}
            />
          </Card>
        </ScrollView>
      </Screen>
    );
  }

  return (
    <Screen>
      <ScrollView
        contentContainerStyle={[
          styles.container,
          { paddingBottom: insets.bottom + space.xxl },
        ]}
      >
        {status.error ? <ErrorBanner message={status.error} /> : null}

        {wakeReason && !recording ? (
          <Card style={{ borderColor: colors.warning }}>
            <Row>
              <Badge label="wake-up call" color={colors.warning} />
            </Row>
            <Text style={[type.body, { marginTop: space.sm }]}>
              {wakeReason}
            </Text>
            <Text style={[type.dim, { marginTop: space.xs }]}>
              Nothing is being recorded yet. Press START when you are ready —
              and tell the people with you.
            </Text>
            <Button
              title="Dismiss"
              variant="ghost"
              onPress={clearWake}
              style={{ marginTop: space.sm }}
            />
          </Card>
        ) : null}

        {/* The recording indicator. Deliberately impossible to miss. */}
        <View
          style={[
            styles.stage,
            recording && { borderColor: colors.record, backgroundColor: '#2A1416' },
          ]}
        >
          <Text style={recording ? styles.stageLabelLive : styles.stageLabel}>
            {recording ? 'RECORDING' : 'Not recording'}
          </Text>
          <Text style={styles.timer}>
            {formatDuration(status.elapsedSeconds)}
          </Text>
          <Text style={type.dim}>
            {recording
              ? `${status.segmentsCaptured} segment${
                  status.segmentsCaptured === 1 ? '' : 's'
                } captured · ${segmentSeconds}s each`
              : 'Everyone present should know this is on.'}
          </Text>
          {/* The saving, made visible. Speech-to-text is ~94% of the running
              cost, so quiet audio never uploaded is the single biggest lever
              in the product — and showing it also means a gate that is
              wrongly discarding everything is noticeable rather than
              silent. It says "skipped", never "silent": the gate measures
              loudness, not speech. */}
          {recording && status.segmentsSkipped > 0 ? (
            <Text style={[type.tiny, { textAlign: 'center' }]}>
              {status.segmentsSkipped} quiet segment
              {status.segmentsSkipped === 1 ? '' : 's'} skipped ·{' '}
              {Math.round(status.secondsSkipped)}s not uploaded
            </Text>
          ) : null}
          {/* Says the one thing that decides whether a day survives: the
              screen must stay on. Measured, not assumed - with the screen
              off this phone stops the segment timer even while a partial
              wake lock is held, inconsistently, which is how an afternoon
              goes missing. Promising a pocket would be the expensive lie. */}
          {recording && !status.nativeCapture ? (
            <Text style={[type.tiny, { color: colors.warning, textAlign: 'center' }]}>
              Leave the screen on — it is held awake for you. Locking the
              phone can silently stop new segments. Keep it charging.
            </Text>
          ) : null}
          {recording && status.nativeCapture ? (
            <Text style={[type.tiny, { textAlign: 'center' }]}>
              Recording is handled by Android while the screen is locked.
              Audio stays on this phone until uploaded. You can also stop from the recording notification.
            </Text>
          ) : null}
          {recording && !status.backgroundCapture ? (
            <Text style={[type.tiny, { color: colors.warning, textAlign: 'center' }]}>
              Background capture needs the full app build.
            </Text>
          ) : null}
        </View>

        <Pressable
          accessibilityRole="button"
          accessibilityLabel={recording ? 'Stop recording' : 'Start recording'}
          onPress={recording ? onStop : start}
          disabled={busy}
          style={({ pressed }) => [
            styles.recordButton,
            {
              backgroundColor: recording ? colors.surfaceAlt : colors.record,
              borderColor: recording ? colors.record : 'transparent',
              opacity: busy ? 0.5 : pressed ? 0.8 : 1,
            },
          ]}
        >
          <Text
            style={[
              styles.recordButtonText,
              { color: recording ? colors.record : '#fff' },
            ]}
          >
            {busy ? '…' : recording ? 'STOP' : 'START'}
          </Text>
        </Pressable>

        {/* Audio the server refused for good. It is NOT in the pending
            count, because it is never going to be sent, and quietly
            folding it into "waiting to upload" would be telling the user
            their recording is on its way when it is not. The local file is
            kept, so it is recoverable by hand. */}
        {status.rejectedUploads > 0 ? (
          <Card style={{ borderColor: colors.danger }}>
            <Row>
              <Badge label="not uploaded" color={colors.danger} />
            </Row>
            <Text style={[type.body, { marginTop: space.sm }]}>
              {status.rejectedUploads} segment
              {status.rejectedUploads === 1 ? ' was' : 's were'} refused by
              the server and will not be retried.
            </Text>
            <Text style={[type.dim, { marginTop: space.xs }]}>
              Usually a segment that grew too long because the phone slept.
              The audio is still on this device.
            </Text>
          </Card>
        ) : null}

        {status.pendingUploads > 0 ? (
          <Card>
            <Row>
              <Badge label="offline queue" color={colors.warning} />
            </Row>
            <Text style={[type.body, { marginTop: space.sm }]}>
              {status.pendingUploads} segment
              {status.pendingUploads === 1 ? '' : 's'} waiting to upload.
            </Text>
            <Text style={[type.dim, { marginTop: space.xs }]}>
              Nothing is lost — audio is stored on the device and sent when the
              server is reachable.
            </Text>
            <Button
              title="Retry now"
              variant="secondary"
              onPress={() => void flush()}
              style={{ marginTop: space.md }}
            />
          </Card>
        ) : null}

        {/* The flagship, given a card rather than a link in a row of
            secondary buttons. Everything else here is about capture; this is
            the only entry point to what the capture was for. */}
        {!recording ? (
          <Card>
            <Text style={type.heading}>Recall</Text>
            <Text style={[type.dim, { marginTop: space.xs }]}>
              Ask about anything you recorded — a day, a place, a person, or
              what was decided. You see exactly what was searched for, and the
              sentences themselves.
            </Text>
            <Button
              title="Ask something"
              onPress={() => router.push('/recall')}
              style={{ marginTop: space.md }}
            />
          </Card>
        ) : null}

        {lastSession && !recording ? (
          <Card>
            <Text style={type.heading}>Processing your conversation</Text>
            <Text style={[type.dim, { marginTop: space.xs }]}>
              Transcribing, then extracting tasks and commitments.
            </Text>
            <Button
              title="Open it"
              variant="secondary"
              onPress={() => router.push(`/conversation/${lastSession}`)}
              style={{ marginTop: space.md }}
            />
          </Card>
        ) : null}

        <Card>
          <Text style={type.heading}>Everything else</Text>
          <View style={{ marginTop: space.xs }}>
            <NavRow
              title="What happened"
              detail="A day in what was said, not how much was recorded"
              onPress={() => router.push('/recap')}
            />
            <NavRow
              title="Saved"
              detail="Links and text you put in, rather than said"
              onPress={() => router.push('/saved')}
            />
            <NavRow
              title="Open loops"
              detail="What you owe, and what you are owed"
              onPress={() => router.push('/loops')}
            />
            <NavRow
              title="People"
              detail="Who you talk to, and what they committed to"
              onPress={() => router.push('/people')}
            />
            <NavRow
              title="About you"
              detail="Your rhythms, and who you are - each line shows why"
              onPress={() => router.push('/profile')}
            />
            <NavRow
              title="Memory"
              detail="Facts the app has gathered about your life"
              onPress={() => router.push('/memory')}
            />
            <NavRow
              title="What changed"
              detail="Things it believed, then stopped believing"
              onPress={() => router.push('/changes')}
            />
            <NavRow
              title="Settings"
              detail="Server, recording, voice and connections"
              onPress={() => router.push('/settings')}
            />
          </View>
        </Card>

        <Card>
          <Row style={{ justifyContent: 'space-between' }}>
            <Text style={type.heading}>Backend</Text>
            <Badge
              label={
                health.isLoading
                  ? 'checking'
                  : health.isError
                    ? 'unreachable'
                    : (health.data?.status ?? 'unknown')
              }
              color={
                health.isError
                  ? colors.danger
                  : health.data?.status === 'ok'
                    ? colors.success
                    : colors.warning
              }
            />
          </Row>
          <Text style={[type.mono, { marginTop: space.sm }]}>{baseUrl}</Text>
          {health.data ? (
            <Text style={[type.dim, { marginTop: space.xs }]}>
              speech: {health.data.transcription_detail}
              {'\n'}model: {health.data.llm_detail}
            </Text>
          ) : null}
          {health.isError ? (
            <Text style={[type.dim, { marginTop: space.xs }]}>
              You can still record — segments queue on the device.
            </Text>
          ) : null}
        </Card>
      </ScrollView>
    </Screen>
  );
}

const styles = StyleSheet.create({
  container: { padding: space.lg, gap: space.md },
  stage: {
    borderWidth: 2,
    borderColor: colors.border,
    borderRadius: radius.lg,
    backgroundColor: colors.surface,
    padding: space.xl,
    alignItems: 'center',
    gap: space.sm,
  },
  stageLabel: {
    ...type.dim,
    letterSpacing: 2,
    textTransform: 'uppercase',
    fontWeight: '700',
  },
  stageLabelLive: {
    color: colors.record,
    letterSpacing: 3,
    fontWeight: '800',
    fontSize: 13,
  },
  timer: {
    fontSize: 52,
    fontWeight: '200',
    color: colors.text,
    fontVariant: ['tabular-nums'],
  },
  recordButton: {
    height: 96,
    borderRadius: radius.pill,
    borderWidth: 2,
    alignItems: 'center',
    justifyContent: 'center',
  },
  recordButtonText: { fontSize: 22, fontWeight: '800', letterSpacing: 2 },
});
