import Constants from 'expo-constants';
import { useRouter } from 'expo-router';
import { HOSTED_SERVER } from '@/config/server';
import { useState } from 'react';
import {
  KeyboardAvoidingView,
  Platform,
  ScrollView,
  StyleSheet,
  Switch,
  TextInput,
  View,
} from 'react-native';
import { Text } from '@/ui/Text';

import {
  useApi,
  useGoogleStatus,
  useHealth,
  useVoiceStatus,
} from '@/api/hooks';
import { phone } from '@/../modules/phone-actions';
import { useLock } from '@/store/lock';
import { useSession } from '@/store/session';
import { AudaxityApi } from '@/api/client';
import { requestPlacePermission } from '@/recording/place';
import { normaliseBaseUrl, useSettings } from '@/store/settings';
import {
  Badge,
  Button,
  Card,
  ErrorBanner,
  NavRow,
  Row,
  Screen,
} from '@/ui/components';
import { AccountDataCard } from '@/ui/AccountDataCard';
import { GoogleCard } from '@/ui/GoogleCard';
import { StorageCard } from '@/ui/StorageCard';
import { VoiceCard } from '@/ui/VoiceCard';
import { Icon } from '@/ui/Icon';
import { Tap } from '@/ui/motion';
import { colors, radius, space, type, themed } from '@/ui/theme';

export default function SettingsScreen() {
  const router = useRouter();
  const settings = useSettings();
  const health = useHealth();
  const api = useApi();
  const account = useSession((s) => s.account);
  const signOut = useSession((s) => s.signOut);
  const lockOn = useLock((s) => s.on);
  const fingerprint = useLock((s) => s.fingerprint);
  const google = useGoogleStatus();
  const voice = useVoiceStatus();
  const [briefingTime, setBriefingTime] = useState('07:00');
  const [wakeResult, setWakeResult] = useState<string | null>(null);

  const [baseUrl, setBaseUrl] = useState(settings.baseUrl);
  const [userId, setUserId] = useState(settings.userId);
  const [segment, setSegment] = useState(String(settings.segmentSeconds));
  const [placeNote, setPlaceNote] = useState<string | null>(null);

  // Permission is requested HERE, from a deliberate tap - never from the
  // recorder. A system dialog appearing as someone starts recording is how
  // you earn a denial.
  const togglePlace = async (next: boolean) => {
    if (!next) {
      await settings.set({ capturePlace: false });
      setPlaceNote('Off. New recordings will have no place attached.');
      return;
    }
    const { granted, detail } = await requestPlacePermission();
    // Storing `true` after a refusal would show an on switch that captures
    // nothing, which is the dishonesty this app avoids elsewhere.
    await settings.set({ capturePlace: granted });
    setPlaceNote(detail);
  };
  const [ownServer, setOwnServer] = useState(false);
  const [probe, setProbe] = useState<string | null>(null);
  const [probing, setProbing] = useState(false);
  const [saved, setSaved] = useState(false);

  async function save() {
    const seconds = Math.min(300, Math.max(10, Number(segment) || 45));
    const chosen = normaliseBaseUrl(baseUrl) || HOSTED_SERVER;
    await settings.set({
      baseUrl: chosen,
      serverChosen: chosen !== HOSTED_SERVER,
      userId: userId.trim() || 'dev-user',
      segmentSeconds: seconds,
    });
    setSegment(String(seconds));
    setSaved(true);
    setTimeout(() => setSaved(false), 2000);
    void health.refetch();
  }

  /** Check the address before saving, so a typo is obvious immediately. */
  async function testConnection() {
    setProbing(true);
    setProbe(null);
    try {
      const url = normaliseBaseUrl(baseUrl);
      if (!url) {
        setProbe('Enter an address first.');
        return;
      }
      const result = await new AudaxityApi(url, userId, 8000).health();
      setProbe(
        `Reached it. speech=${result.transcription_provider}` +
          `${result.transcription_ready ? '' : ' (not ready)'}, ` +
          `model=${result.llm_provider}` +
          `${result.llm_ready ? '' : ' (not ready)'}`,
      );
    } catch (error) {
      setProbe(error instanceof Error ? error.message : String(error));
    } finally {
      setProbing(false);
    }
  }

  return (
    <Screen>
      <KeyboardAvoidingView
        style={{ flex: 1 }}
        behavior={Platform.OS === 'ios' ? 'padding' : undefined}
      >
        <ScrollView contentContainerStyle={styles.container}>
          {account ? (
            <Card>
              <NavRow
                title={account.displayName || 'Your profile'}
                detail="Your card, your year, your milestones"
                icon="person"
                tint={colors.lilac}
                onPress={() => router.push('/you')}
              />
              <NavRow
                title="Privacy lock"
                detail={
                  !lockOn
                    ? 'Off. Anyone with this phone unlocked can open Audaxity'
                    : fingerprint
                      ? 'On. Opens with your fingerprint or PIN'
                      : 'On. Opens with your PIN'
                }
                icon="lock"
                tint={lockOn ? colors.mint : colors.butter}
                onPress={() => router.push('/privacy')}
              />
            </Card>
          ) : null}

          <Card>
            <Text style={type.heading}>Server</Text>
            <Text style={[type.dim, { marginTop: space.xs }]}>
              {baseUrl === HOSTED_SERVER
                ? 'Audaxity’s own server. Nothing to set up.'
                : `Your own server: ${baseUrl}`}
            </Text>
            {!ownServer ? (
              <Button
                title="Use my own server"
                variant="ghost"
                onPress={() => setOwnServer(true)}
                style={{ marginTop: space.sm }}
              />
            ) : (
            <>
            <Text style={[type.dim, { marginTop: space.sm }]}>
              For development: a computer on this Wi-Fi, started with
              --host 0.0.0.0. Your phone cannot reach &ldquo;localhost&rdquo;.
            </Text>
            <TextInput
              value={baseUrl}
              onChangeText={setBaseUrl}
              placeholder="http://192.168.1.20:8000"
              placeholderTextColor={colors.textFaint}
              autoCapitalize="none"
              autoCorrect={false}
              keyboardType="url"
              style={styles.input}
            />
            <Row style={{ marginTop: space.md, gap: space.sm }}>
              <Button
                title="Test connection"
                variant="secondary"
                onPress={() => void testConnection()}
                loading={probing}
                style={{ flex: 1 }}
              />
              <Button
                title={saved ? 'Saved' : 'Save'}
                onPress={() => void save()}
                style={{ flex: 1 }}
              />
            </Row>
            {probe ? (
              <Text style={[type.dim, { marginTop: space.md }]}>{probe}</Text>
            ) : null}
            {baseUrl !== HOSTED_SERVER ? (
              <Button
                title="Back to Audaxity’s server"
                variant="ghost"
                onPress={() => {
                  setBaseUrl(HOSTED_SERVER);
                  void settings.set({ baseUrl: HOSTED_SERVER, serverChosen: false });
                  setOwnServer(false);
                }}
                style={{ marginTop: space.sm }}
              />
            ) : null}
            </>
            )}
          </Card>

          <Card>
            <Text style={type.heading}>Recording</Text>
            <Text style={[type.dim, { marginTop: space.xs }]}>
              Audio is uploaded in segments. Shorter segments start processing
              sooner and survive a dropped connection better; longer ones use
              less battery.
            </Text>
            <TextInput
              value={segment}
              onChangeText={setSegment}
              keyboardType="number-pad"
              style={styles.input}
            />
            <Text style={type.tiny}>seconds per segment (10–300)</Text>
            <Button
              title={saved ? 'Saved' : 'Save'}
              variant="secondary"
              onPress={() => void save()}
              style={{ marginTop: space.sm }}
            />
          </Card>


          {phone ? (
            <Card>
              <Text style={type.heading}>Keep recording in your pocket</Text>
              <Text style={[type.dim, { marginTop: space.xs }]}>
                Recording carries on in other apps and with the screen locked.
                Some phones, Oppo, OnePlus and Realme among them, still close
                apps to save battery. Two settings stop that, and only you can
                change them:
              </Text>
              <Text style={[type.body, { marginTop: space.sm }]}>
                1. Battery usage: allow background activity.{'\n'}
                2. Recent apps: open the menu on Audaxity and lock it.
              </Text>
              <Button
                title="Open app settings"
                variant="secondary"
                onPress={() => phone?.openAppSettings()}
                style={{ marginTop: space.md }}
              />
            </Card>
          ) : null}

          {Platform.OS === 'android' ? (
            <Card>
              <NavRow
                title="Phone calls"
                detail={settings.importCalls ? 'Every recorded call is added' : 'Off'}
                icon="call"
                tint={colors.mint}
                onPress={() => router.push('/calls')}
              />
            </Card>
          ) : null}

          <Card>
            <Row style={{ justifyContent: 'space-between' }}>
              <Text style={type.heading}>Remember places</Text>
              <Switch
                value={settings.capturePlace}
                onValueChange={(next) => void togglePlace(next)}
                trackColor={{ false: colors.line, true: colors.mint }}
                thumbColor={settings.capturePlace ? colors.ink : colors.surface}
              />
            </Row>
            <Text style={[type.dim, { marginTop: space.xs }]}>
              Attaches a rough place to each recording, so you can later ask
              what was said at the office or at a cafe.
            </Text>
            <Text style={[type.tiny, { marginTop: space.sm }]}>
              Kept to about 110 metres - the neighbourhood, not the doorstep.
              Your exact position never leaves the phone, and a place is taken
              only while you are actually recording. Audaxity never keeps a
              record of where you go otherwise.
            </Text>
            {/* Said plainly, because it is the one thing that cannot be
                undone by changing your mind later. */}
            <Text style={[type.tiny, { marginTop: space.sm }]}>
              Turning this on later will not fill in past recordings. Where
              you were is the one thing that cannot be worked out afterwards
              from the audio.
            </Text>
            {placeNote ? (
              <Text style={[type.tiny, { marginTop: space.sm }]}>
                {placeNote}
              </Text>
            ) : null}
          </Card>

          <Card>
            <Text style={type.heading}>Account</Text>
            <Text style={[type.body, { marginTop: space.sm }]}>
              {account?.email ?? 'Not signed in'}
            </Text>
            <Text style={[type.dim, { marginTop: space.xs }]}>
              Timezone: {settings.tz}
            </Text>
            {account ? (
              <Button
                title="Sign out"
                variant="danger"
                onPress={() => void signOut()}
                style={{ marginTop: space.md }}
              />
            ) : null}
          </Card>

          <GoogleCard
            api={api}
            status={google.data}
            loading={google.isLoading}
            onChanged={() => void google.refetch()}
          />

          <StorageCard />

          {account ? <AccountDataCard onErased={() => void signOut()} /> : null}

        <VoiceCard
            status={voice.data}
            loading={voice.isLoading}
            onChanged={() => void voice.refetch()}
          />

          <Card>
            <Text style={type.heading}>Morning briefing</Text>
            <Text style={[type.dim, { marginTop: space.xs }]}>
              A summary each morning of what is due, what is overdue and what
              still needs a date — in your own timezone.
            </Text>
            <TextInput
              value={briefingTime}
              onChangeText={setBriefingTime}
              placeholder="07:00"
              placeholderTextColor={colors.textFaint}
              style={styles.input}
            />
            <Row style={{ marginTop: space.md, gap: space.sm }}>
              <Button
                title="Save time"
                variant="secondary"
                onPress={() =>
                  void api?.updateMe({ briefing_time: briefingTime })
                }
                style={{ flex: 1 }}
              />
              <Button
                title="Turn off"
                variant="ghost"
                onPress={() =>
                  void api?.updateMe({ briefing_enabled: false })
                }
                style={{ flex: 1 }}
              />
            </Row>
          </Card>

          <Card>
            <Text style={type.heading}>Wake-up call</Text>
            <Text style={[type.dim, { marginTop: space.xs }]}>
              Anything that can reach your server can ask you to start
              recording — a cron job, a calendar hook, another device. It
              sends a notification; recording still starts only when you press
              the button. Nothing listens without that tap.
            </Text>
            <Button
              title="Send one to this phone"
              variant="secondary"
              onPress={async () => {
                try {
                  const result = await api?.requestWake('Test wake-up call');
                  setWakeResult(
                    result?.sent
                      ? `Sent to ${result.sent} device(s).`
                      : (result?.detail ?? 'Nothing sent.'),
                  );
                } catch (error) {
                  setWakeResult(String(error));
                }
              }}
              style={{ marginTop: space.md }}
            />
            {wakeResult ? (
              <Text style={[type.dim, { marginTop: space.sm }]}>{wakeResult}</Text>
            ) : null}
          </Card>

          <Card>
            <Row style={{ justifyContent: 'space-between' }}>
              <Text style={type.heading}>Status</Text>
              <Badge
                label={
                  health.isError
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
            <Text style={[type.dim, { marginTop: space.sm }]}>
              Audaxity {Constants.expoConfig?.version ?? ''}
            </Text>
            {health.data ? (
              <Text style={[type.dim, { marginTop: space.sm }]}>
                speech: {health.data.transcription_detail}
                {'\n'}model: {health.data.llm_detail}
                {'\n'}queued jobs: {health.data.pipeline_pending_jobs}
              </Text>
            ) : null}
          </Card>

          <Card>
            <Text style={type.heading}>Look</Text>
            <Text style={[type.dim, { marginTop: space.sm }]}>
              Light, dark, or whatever your phone is set to.
            </Text>
            <View style={styles.themeRow}>
              {(
                [
                  { key: 'system', label: 'Auto', icon: 'contrast' },
                  { key: 'light', label: 'Light', icon: 'light_mode' },
                  { key: 'dark', label: 'Dark', icon: 'dark_mode' },
                ] as const
              ).map((option) => {
                const on = settings.themeMode === option.key;
                return (
                  <Tap
                    key={option.key}
                    accessibilityRole="radio"
                    accessibilityState={{ selected: on }}
                    onPress={() => void settings.set({ themeMode: option.key })}
                    style={[styles.themeOption, on && styles.themeOptionOn]}
                  >
                    <Icon name={option.icon} size={22} color={on ? colors.onInk : colors.text} />
                    <Text style={[styles.themeLabel, on && { color: colors.onInk }]}>
                      {option.label}
                    </Text>
                  </Tap>
                );
              })}
            </View>
          </Card>

          {account ? (
            <Card>
              <NavRow
                title="How to use Audaxity"
                detail="Each thing in a few steps, and what to do when something looks wrong"
                icon="help"
                tint={colors.sky}
                onPress={() => router.push('/help')}
              />
            </Card>
          ) : null}

          <Card>
            <Text style={type.heading}>Privacy</Text>
            <Text style={[type.dim, { marginTop: space.sm }]}>
              Recording is always visible while it runs, and stopping is one
              tap. Deleting a conversation removes its audio, its transcript
              and anything derived only from it.
            </Text>
            <Text style={[type.dim, { marginTop: space.sm }]}>
              Tell the people you are with that you are recording. In many
              places that is also the law.
            </Text>
          </Card>

          <View style={{ height: space.xxl }} />
        </ScrollView>
      </KeyboardAvoidingView>
    </Screen>
  );
}

const styles = themed(() => StyleSheet.create({
  container: { padding: space.lg },
  input: {
    marginTop: space.md,
    color: colors.text,
    backgroundColor: colors.surfaceAlt,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: radius.md,
    paddingHorizontal: space.md,
    paddingVertical: space.md,
    fontSize: 15,
  },
  themeRow: { flexDirection: 'row', gap: space.sm, marginTop: space.md },
  themeOption: {
    flex: 1,
    alignItems: 'center',
    gap: 6,
    paddingVertical: space.md,
    borderRadius: radius.lg,
    backgroundColor: colors.surfaceAlt,
  },
  themeOptionOn: { backgroundColor: colors.ink },
  themeLabel: { fontSize: 13, fontWeight: '600', color: colors.text },
}));
