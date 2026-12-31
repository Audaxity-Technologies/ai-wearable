/**
 * Home: record, see what's waiting, and find every feature from one screen.
 *
 * The rule for this screen is that nobody should have to hunt. Everything
 * the app can do is a labelled tile here, with one line saying what it is
 * for, so a feature is found by reading, not by exploring menus.
 *
 * Privacy is a UI requirement here, not a setting: while recording, the screen
 * says so unmistakably and a single tap stops it. The brief is explicit that
 * recording must be deliberate and visible, and that has to be true of the
 * phone before it can be true of the band.
 */

import { type Href, useRouter } from 'expo-router';
import { useEffect, useState } from 'react';
import { ScrollView, StyleSheet, View } from 'react-native';
import { Text } from '@/ui/Text';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { silenceRemoved } from '@/actions/moveTask';
import { ApiError } from '@/api/client';
import { planEvening } from '@/notifications/evening';
import { useApi, useBriefing, useHealth, useLifeline, useSessions, useStanding } from '@/api/hooks';
import { obtainPushToken, registerDevice } from '@/notifications/push';
import { useRecorder } from '@/recording/useRecorder';
import { useSession } from '@/store/session';
import { useSettings } from '@/store/settings';
import { useWakeStore } from '@/store/wake';
import {
  Badge,
  Button,
  Card,
  ErrorBanner,
  Row,
  Screen,
} from '@/ui/components';
import { Icon, type IconName } from '@/ui/Icon';
import { Logo } from '@/ui/Logo';
import { LockOffer } from '@/ui/LockOffer';
import { Avatar } from '@/ui/ProfileCard';
import { FirstSteps, PRACTICE } from '@/ui/FirstSteps';
import { SurveyCard } from '@/ui/SurveyCard';
import { JustCaught } from '@/ui/JustCaught';
import { talkTime } from '@/ui/Lifeline';
import { Appear, Beacon, Pulse, Tap, Waveform } from '@/ui/motion';
import {
  alpha,
  colors,
  font,
  formatDuration,
  formatWhen,
  radius,
  space,
  statusLabel,
  type,
  themed,
} from '@/ui/theme';

type Tint = 'sky' | 'peach' | 'mint' | 'lilac' | 'pink' | 'butter' | 'coral';

/** The two most-used places, drawn large. */
const HEROES: { icon: IconName; title: string; detail: string; href: Href; tint: Tint }[] = [
  { icon: 'manage_search', title: 'Recall', detail: 'Find what was said, word for word', href: '/ask?mode=recall&open=1', tint: 'sky' },
  { icon: 'sync_alt', title: 'Open loops', detail: 'What you owe, and are owed', href: '/loops', tint: 'peach' },
];

/** Everything else, all visible at once, nothing behind a menu. */
const FEATURES: { icon: IconName; title: string; href: Href; tint: Tint }[] = [
  { icon: 'forum', title: 'Talks', href: '/conversations', tint: 'lilac' },
  { icon: 'chat', title: 'Ask', href: '/ask?mode=ask&open=1', tint: 'pink' },
  { icon: 'group', title: 'People', href: '/people', tint: 'mint' },
  { icon: 'person', title: 'Your profile', href: '/you', tint: 'butter' },
  { icon: 'psychology', title: 'Memory', href: '/memory', tint: 'lilac' },
  { icon: 'bookmark', title: 'Saved', href: '/saved', tint: 'sky' },
  { icon: 'history', title: 'Changes', href: '/changes', tint: 'peach' },
  { icon: 'date_range', title: 'Your week', href: '/review', tint: 'mint' },
  { icon: 'settings', title: 'Settings', href: '/settings', tint: 'pink' },
];

function greeting(now = new Date()): string {
  const h = now.getHours();
  if (h < 5) return 'Up late';
  if (h < 12) return 'Good morning';
  if (h < 17) return 'Good afternoon';
  return 'Good evening';
}

export default function RecordScreen() {
  const api = useApi();
  const router = useRouter();
  const insets = useSafeAreaInsets();
  const baseUrl = useSettings((s) => s.baseUrl);
  const deviceId = useSettings((s) => s.deviceId);
  const health = useHealth();
  const briefing = useBriefing();
  const sessions = useSessions();
  const today = useLifeline(null);
  const name = useSession((s) => s.account?.displayName) ?? '';
  const cardColor = useStanding().data?.card_color ?? 'lilac';
  const { status, start, stop, flush } = useRecorder(api);
  const [lastSession, setLastSession] = useState<string | null>(null);
  const welcomed = useSettings((s) => s.welcomed);
  const guide = useSettings((s) => s.guide);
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
    // It asks for permission, which would land on top of the welcome.
    if (!api || !health.isSuccess || !welcomed) return;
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
  }, [api, health.isSuccess, deviceId, welcomed]);

  useEffect(() => {
    if (!api || !health.isSuccess) return;
    void silenceRemoved(async (id, kind) => {
      try {
        return kind === 'task'
          ? (await api.getTask(id)).status === 'cancelled'
          : (await api.getAction(id)).status === 'rejected';
      } catch (error) {
        return error instanceof ApiError && error.code === 'not_found';
      }
    });
  }, [api, health.isSuccess]);

  // "Close the day", at nine, on days with something in them.
  const todayDate = today.data?.date;
  const talksToday = today.data?.talks ?? 0;
  const promisesToday = today.data?.promises ?? 0;
  useEffect(() => {
    if (!todayDate) return;
    void planEvening({ date: todayDate, talks: talksToday, promises: promisesToday });
  }, [todayDate, talksToday, promisesToday]);

  // The tour, once. Triggered from here rather than the root layout,
  // because only here is the navigator certainly mounted to receive it.
  useEffect(() => {
    if (!welcomed) router.push('/welcome');
  }, [welcomed, router]);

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
        <ScrollView
          contentContainerStyle={[styles.container, { paddingTop: insets.top + space.xl }]}
        >
          <Appear>
            <View style={{ alignItems: 'center', gap: space.md, marginBottom: space.lg }}>
              <Logo size={96} />
              <Text style={type.title}>Welcome to Audaxity</Text>
            </View>
          </Appear>
          <Appear index={1}>
            <Card>
              <Text style={type.heading}>Connect to your server</Text>
              <Text style={[type.dim, { marginTop: space.sm }]}>
                Audaxity keeps your memory on your own server. Enter its
                address once in Settings and you are ready.
              </Text>
              <Button
                title="Open settings"
                onPress={() => router.push('/settings')}
                style={{ marginTop: space.lg }}
              />
            </Card>
          </Appear>
        </ScrollView>
      </Screen>
    );
  }

  const online = health.isSuccess && health.data?.status === 'ok';
  const brief = briefing.data;
  const waiting: { label: string; tint: string; href: Href }[] = [];
  if (brief?.pending_approvals)
    waiting.push({ label: `${brief.pending_approvals} to approve`, tint: colors.butter, href: '/approvals' });
  if (brief?.overdue.length)
    waiting.push({ label: `${brief.overdue.length} overdue`, tint: colors.coral, href: '/tasks' });
  if (brief?.due_today.length)
    waiting.push({ label: `${brief.due_today.length} due today`, tint: colors.mint, href: '/tasks' });
  const recent = (sessions.data ?? []).slice(0, 3);
  const day = today.data;

  return (
    <Screen>
      <ScrollView
        contentContainerStyle={[
          styles.container,
          { paddingTop: insets.top + space.md, paddingBottom: space.xxl },
        ]}
      >
        {/* Header: the mark, and whether the server is reachable. */}
        <Appear>
          <Row style={{ justifyContent: 'space-between' }}>
            <Row style={{ gap: space.sm }}>
              <Logo size={34} />
              <Text style={styles.brand}>Audaxity</Text>
            </Row>
            <Row style={{ gap: space.sm }}>
            <Tap
              accessibilityLabel="How to use Audaxity"
              onPress={() => router.push('/help')}
              hitSlop={6}
              style={styles.helpButton}
            >
              <Icon name="help" size={20} color={colors.textDim} />
            </Tap>
            <Tap
              accessibilityLabel={online ? 'Connected. Open settings' : 'Not connected. Open settings'}
              onPress={() => router.push('/settings')}
              style={online ? styles.helpButton : styles.statusPill}
            >
              <View
                style={[
                  styles.dot,
                  {
                    backgroundColor: health.isLoading
                      ? colors.textFaint
                      : online
                        ? colors.success
                        : colors.danger,
                  },
                ]}
              />
              {/* Words only when something is wrong: it leaves room for you. */}
              {online ? null : (
                <Text style={styles.statusText}>{health.isLoading ? 'Checking' : 'Offline'}</Text>
              )}
            </Tap>
            <Tap accessibilityLabel="Your profile" onPress={() => router.push('/you')} hitSlop={6}>
              <Avatar name={name} color={colors[cardColor]} size={36} />
            </Tap>
            </Row>
          </Row>
        </Appear>

        {/* The greeting is the brief: what is waiting, on pastel marks. */}
        <Appear index={1}>
          <Text style={styles.greet}>
            {greeting()}
            {waiting.length ? (
              <>
                {', you have '}
                {waiting.map((w, i) => (
                  <Text key={w.label}>
                    <Text
                      onPress={() => router.push(w.href)}
                      style={[styles.mark, { backgroundColor: w.tint }]}
                    >
                      {' '}
                      {w.label}{' '}
                    </Text>
                    {i < waiting.length - 2 ? ', ' : i === waiting.length - 2 ? ' and ' : '.'}
                  </Text>
                ))}
              </>
            ) : (
              <Text style={{ color: colors.textDim }}>. Nothing urgent, a good day to listen.</Text>
            )}
          </Text>
        </Appear>

        {status.error ? <ErrorBanner message={status.error} /> : null}

        {/* One thing at a time: these wait until the first steps are over. */}
        {!recording && !guide ? <SurveyCard /> : null}
        {!recording && !guide ? <LockOffer conversations={sessions.data?.length ?? 0} /> : null}

        {wakeReason && !recording ? (
          <Card style={{ backgroundColor: colors.butter }}>
            <Row>
              <Icon name="alarm" size={18} color={colors.onPastel} />
              <Text style={[styles.cardTitle, { color: colors.onPastel }]}>Wake-up call</Text>
            </Row>
            <Text style={[type.body, { marginTop: space.sm, color: colors.onPastel }]}>
              {wakeReason}
            </Text>
            <Text style={[type.dim, { marginTop: space.xs, color: alpha(colors.onPastel, 0.7) }]}>
              Nothing is being recorded yet. Press record when you are ready,
              and tell the people with you.
            </Text>
            <Button title="Dismiss" variant="primary" onPress={clearWake} style={{ marginTop: space.md }} />
          </Card>
        ) : null}

        {guide && !recording && !busy && sessions.isSuccess ? (
          <FirstSteps sessions={sessions.data} onRecord={() => void start()} />
        ) : null}

        {/* Recording: the one thing on screen that cannot be missed. */}
        <Appear index={2}>
          <View style={[styles.stage, recording && styles.stageLive]}>
            <Row style={{ justifyContent: 'space-between', alignSelf: 'stretch' }}>
              <Row style={{ gap: 8 }}>
                {recording ? <Beacon color={colors.onPastel} size={8} /> : null}
                <Text style={[styles.stageLabel, recording && { color: colors.onPastel }]}>
                  {recording ? 'Recording' : busy ? 'One moment' : 'Ready when you are'}
                </Text>
              </Row>
              <Text style={[styles.timer, recording && { color: colors.onPastel }]}>
                {formatDuration(status.elapsedSeconds)}
              </Text>
            </Row>

            <View style={styles.recordWrap}>
              <Pulse active={recording} color={colors.onPastel} size={124} />
              <Tap
                accessibilityLabel={recording ? 'Stop recording' : 'Start recording'}
                onPress={recording ? onStop : start}
                disabled={busy}
               
                style={[
                  styles.recordButton,
                  {
                    backgroundColor: recording ? colors.onPastel : colors.coral,
                    opacity: busy ? 0.5 : 1,
                  },
                ]}
              >
                <Icon
                  name={busy ? 'hourglass_empty' : recording ? 'stop' : 'mic'}
                  size={46}
                  color={recording ? colors.coral : colors.onPastel}
                />
              </Tap>
            </View>

            <Waveform active={recording} color={recording ? colors.onPastel : alpha(colors.onInk, 0.25)} />
            <Text style={[styles.stageHint, recording && { color: alpha(colors.onPastel, 0.75) }]}>
              {recording
                ? `${status.segmentsCaptured} segment${status.segmentsCaptured === 1 ? '' : 's'} captured · tap to stop`
                : 'Tap to start. Let everyone present know it is on.'}
            </Text>
            {recording && status.segmentsSkipped > 0 ? (
              <Text style={[styles.stageSmall, { color: alpha(colors.onPastel, 0.7) }]}>
                {status.segmentsSkipped} quiet segment
                {status.segmentsSkipped === 1 ? '' : 's'} skipped ·{' '}
                {Math.round(status.secondsSkipped)}s not uploaded
              </Text>
            ) : null}
            {recording && !status.nativeCapture ? (
              <Text style={[styles.stageSmall, { color: colors.onPastel }]}>
                Leave the screen on: it is held awake for you. Locking the
                phone can silently stop new segments. Keep it charging.
              </Text>
            ) : null}
            {recording && status.nativeCapture ? (
              <Text style={[styles.stageSmall, { color: alpha(colors.onPastel, 0.7) }]}>
                Keeps recording with the screen locked. Stop it here or from
                the notification.
              </Text>
            ) : null}
            {recording && !status.backgroundCapture ? (
              <Text style={[styles.stageSmall, { color: colors.onPastel }]}>
                Background capture needs the full app build.
              </Text>
            ) : null}
          </View>
        </Appear>

        {guide && recording && (sessions.data ?? []).length === 0 ? (
          <Card style={{ backgroundColor: colors.mint }}>
            <Text style={[styles.cardTitle, { color: colors.onPastel }]}>On your own? Say this</Text>
            <Text style={[type.body, { marginTop: space.xs, color: colors.onPastel }]}>“{PRACTICE}”</Text>
            <Text style={[type.dim, { marginTop: space.sm, color: alpha(colors.onPastel, 0.78) }]}>
              Then tap the button to stop. You can delete this talk afterwards.
            </Text>
          </Card>
        ) : null}

        {status.rejectedUploads > 0 ? (
          <Card style={{ backgroundColor: colors.dangerSoft }}>
            <Text style={[styles.cardTitle, { color: colors.danger }]}>Not uploaded</Text>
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
              <Badge label="offline queue" color={colors.butter} />
            </Row>
            <Text style={[type.body, { marginTop: space.sm }]}>
              {status.pendingUploads} segment
              {status.pendingUploads === 1 ? '' : 's'} waiting to upload.
            </Text>
            <Text style={[type.dim, { marginTop: space.xs }]}>
              Nothing is lost: audio stays on the phone and is sent when the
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

        {lastSession && !recording ? <JustCaught sessionId={lastSession} /> : null}

        {/* The first day: one short talk is enough to see what it does. */}
        {!guide && !lastSession && !recording && sessions.isSuccess && (sessions.data ?? []).length === 0 ? (
          <Card style={{ backgroundColor: colors.butter }}>
            <Text style={[styles.cardTitle, { color: colors.onPastel }]}>Try it with one talk</Text>
            <Text style={[type.dim, { marginTop: space.xs, color: alpha(colors.onPastel, 0.75) }]}>
              Record two minutes of a real conversation: a plan with someone, a call on speaker,
              or just tell it what you need to do this week. A few minutes after you stop, you
              will see the summary, the tasks it found, and a drafted follow-up.
            </Text>
          </Card>
        ) : null}

        {/* Today so far, and the door to the Lifeline. */}
        {!recording ? (
          <Appear index={3}>
            <Tap
              accessibilityLabel="Open your Lifeline"
              onPress={() => router.push('/lifeline')}
             
              style={styles.today}
            >
              <View style={{ flex: 1, gap: 4 }}>
                <Text style={styles.todayKicker}>YOUR DAY SO FAR</Text>
                <Text style={styles.todayLine}>
                  {day && day.talks
                    ? `${day.talks} talk${day.talks === 1 ? '' : 's'} · ${talkTime(day.talk_s)}`
                    : 'Nothing yet'}
                </Text>
                <Text style={styles.todaySub}>
                  {day && day.talks
                    ? `${day.promises} promise${day.promises === 1 ? '' : 's'}, ${day.decisions} decision${day.decisions === 1 ? '' : 's'}`
                    : 'Your Lifeline grows as you record'}
                </Text>
              </View>
              <View style={styles.todayLineArt}>
                <View style={styles.todayTrunk} />
                {[colors.mint, colors.pink, colors.butter].map((tint, i) => (
                  <View
                    key={tint}
                    style={[
                      styles.todayBranch,
                      { top: 10 + i * 22, backgroundColor: tint, width: 26 + ((i * 13) % 20) },
                    ]}
                  />
                ))}
                <View style={styles.todayTip}>
                  <Beacon color={colors.coral} size={10} />
                </View>
              </View>
            </Tap>
          </Appear>
        ) : null}

        {/* Ask: shaped like a search bar, because that is what it is. */}
        {!recording ? (
          <Appear index={4}>
            <Tap
              accessibilityLabel="Ask anything"
              onPress={() => router.push('/ask')}
              style={styles.askBar}
            >
              <Icon name="auto_awesome" size={22} color={colors.onPastel} />
              <Text style={styles.askText}>Ask anything about your past…</Text>
              <View style={styles.askMic}>
                <Icon name="mic" size={18} color={colors.pink} />
              </View>
            </Tap>
          </Appear>
        ) : null}

        {/* Everything else, all visible at once. */}
        {!recording ? (
          <>
            <Appear index={5}>
              <Text style={styles.section}>Explore</Text>
            </Appear>
            <View style={styles.heroRow}>
              {HEROES.map((f, i) => (
                <Appear key={f.title} index={6 + i} style={{ flex: 1 }}>
                  <Tap
                    accessibilityLabel={`${f.title}. ${f.detail}`}
                    onPress={() => router.push(f.href)}
                    style={[styles.heroTile, { backgroundColor: colors[f.tint] }]}
                  >
                    <View style={styles.heroIcon}>
                      <Icon name={f.icon} size={22} color={colors.onPastel} />
                    </View>
                    <View>
                      <Text style={styles.heroTitle}>{f.title}</Text>
                      <Text style={styles.heroDetail} numberOfLines={2}>
                        {f.detail}
                      </Text>
                    </View>
                  </Tap>
                </Appear>
              ))}
            </View>
            <View style={styles.grid}>
              {FEATURES.map((f, i) => (
                <Appear key={f.title} index={8 + Math.floor(i / 3)} style={styles.tileCell}>
                  <Tap
                    accessibilityLabel={f.title}
                    onPress={() => router.push(f.href)}
                    style={styles.tile}
                  >
                    <View style={[styles.tileIcon, { backgroundColor: colors[f.tint] }]}>
                      <Icon name={f.icon} size={20} color={colors.onPastel} />
                    </View>
                    <Text style={styles.tileTitle} numberOfLines={1}>
                      {f.title}
                    </Text>
                  </Tap>
                </Appear>
              ))}
            </View>
          </>
        ) : null}

        {/* The last few conversations, one tap away. */}
        {!recording && recent.length ? (
          <>
            <Row style={{ justifyContent: 'space-between', marginTop: space.sm }}>
              <Text style={styles.section}>Recent</Text>
              <Tap onPress={() => router.push('/conversations')} style={styles.seeAll}>
                <Text style={styles.seeAllText}>See all</Text>
              </Tap>
            </Row>
            {recent.map((s, i) => (
              <Appear key={s.id} index={12 + i}>
                <Tap
                  onPress={() => router.push(`/conversation/${s.id}`)}
                  style={styles.recentRow}
                >
                  <View style={[styles.tileIcon, { backgroundColor: [colors.lilac, colors.mint, colors.pink][i % 3] }]}>
                    <Icon name="graphic_eq" size={20} color={colors.onPastel} />
                  </View>
                  <View style={{ flex: 1 }}>
                    <Text style={styles.recentTitle} numberOfLines={1}>
                      {s.title ?? 'Untitled conversation'}
                    </Text>
                    <Text style={type.tiny}>
                      {formatWhen(s.started_at)} · {formatDuration(s.duration_s)} ·{' '}
                      {statusLabel(s.status)}
                    </Text>
                  </View>
                  <Icon name="chevron_right" size={20} color={colors.textFaint} />
                </Tap>
              </Appear>
            ))}
          </>
        ) : null}

        {health.isError ? (
          <Card style={{ backgroundColor: colors.dangerSoft }}>
            <Row>
              <Icon name="cloud_off" size={18} color={colors.danger} />
              <Text style={[styles.cardTitle, { color: colors.danger }]}>Can&rsquo;t reach your server</Text>
            </Row>
            <Text style={[type.mono, { marginTop: space.sm }]}>{baseUrl}</Text>
            <Text style={[type.dim, { marginTop: space.xs }]}>
              You can still record: segments wait on the phone and upload
              when it is back.
            </Text>
          </Card>
        ) : null}
      </ScrollView>
    </Screen>
  );
}

const styles = themed(() => StyleSheet.create({
  container: { padding: space.lg, gap: space.lg },
  brand: { fontFamily: font.display, fontSize: 20, color: colors.text, letterSpacing: -0.3 },
  helpButton: {
    width: 36,
    height: 36,
    borderRadius: 18,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: colors.surface,
  },
  statusPill: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    paddingHorizontal: space.md,
    paddingVertical: 7,
    borderRadius: radius.pill,
    backgroundColor: colors.surface,
  },
  statusText: { fontSize: 12, fontWeight: '600', color: colors.textDim },
  dot: { width: 8, height: 8, borderRadius: 4 },
  greet: { fontFamily: font.serif, fontSize: 36, lineHeight: 44, color: colors.text },
  mark: { color: colors.onPastel },
  cardTitle: { fontFamily: font.displayMedium, fontSize: 18, color: colors.text },
  stage: {
    borderRadius: 32,
    backgroundColor: colors.ink,
    paddingVertical: space.lg,
    paddingHorizontal: space.lg,
    alignItems: 'center',
    gap: space.sm,
  },
  stageLive: { backgroundColor: colors.coral },
  stageLabel: { fontSize: 13, fontWeight: '600', color: alpha(colors.onInk, 0.7) },
  timer: {
    fontFamily: font.display,
    fontSize: 20,
    color: alpha(colors.onInk, 0.85),
    fontVariant: ['tabular-nums'],
  },
  recordWrap: {
    width: 160,
    height: 160,
    alignItems: 'center',
    justifyContent: 'center',
  },
  recordButton: {
    width: 124,
    height: 124,
    borderRadius: 62,
    alignItems: 'center',
    justifyContent: 'center',
    elevation: 10,
    shadowColor: colors.coral,
    shadowOpacity: 0.6,
    shadowRadius: 22,
  },
  stageHint: { fontSize: 13, color: alpha(colors.onInk, 0.6), textAlign: 'center' },
  stageSmall: { fontSize: 11.5, textAlign: 'center', lineHeight: 16 },
  today: {
    flexDirection: 'row',
    alignItems: 'center',
    backgroundColor: colors.lilac,
    borderRadius: radius.xl,
    padding: space.lg,
    gap: space.md,
  },
  todayKicker: { fontSize: 11, fontWeight: '700', letterSpacing: 1.2, color: alpha(colors.onPastel, 0.6) },
  todayLine: { fontFamily: font.displayHeavy, fontSize: 26, letterSpacing: -0.5, color: colors.onPastel },
  todaySub: { fontSize: 13, color: alpha(colors.onPastel, 0.7) },
  todayLineArt: { width: 64, height: 86 },
  todayTrunk: {
    position: 'absolute',
    left: 8,
    top: 0,
    bottom: 10,
    width: 3,
    borderRadius: 2,
    backgroundColor: alpha(colors.onPastel, 0.35),
  },
  todayBranch: {
    position: 'absolute',
    left: 14,
    height: 12,
    borderRadius: 6,
    borderWidth: 2,
    borderColor: colors.onPastel,
  },
  todayTip: { position: 'absolute', left: 4, bottom: 0 },
  askBar: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.md,
    backgroundColor: colors.pink,
    borderRadius: radius.pill,
    paddingLeft: space.lg,
    paddingRight: 6,
    height: 58,
  },
  askText: { flex: 1, fontSize: 15, fontWeight: '500', color: alpha(colors.onPastel, 0.75) },
  askMic: {
    width: 46,
    height: 46,
    borderRadius: 23,
    backgroundColor: colors.onPastel,
    alignItems: 'center',
    justifyContent: 'center',
  },
  section: { fontFamily: font.display, fontSize: 22, color: colors.text, letterSpacing: -0.3 },
  heroRow: { flexDirection: 'row', gap: space.sm },
  heroTile: {
    borderRadius: radius.xl,
    padding: space.lg,
    minHeight: 150,
    justifyContent: 'space-between',
  },
  heroIcon: {
    width: 44,
    height: 44,
    borderRadius: 22,
    backgroundColor: 'rgba(255,255,255,0.6)',
    alignItems: 'center',
    justifyContent: 'center',
  },
  heroTitle: { fontFamily: font.display, fontSize: 20, color: colors.onPastel },
  heroDetail: { fontSize: 12.5, color: alpha(colors.onPastel, 0.7), marginTop: 2 },
  grid: { flexDirection: 'row', flexWrap: 'wrap', marginHorizontal: -space.xs },
  tileCell: { width: '33.333%', padding: space.xs },
  tile: {
    backgroundColor: colors.surface,
    borderRadius: radius.lg,
    paddingVertical: space.md + 2,
    paddingHorizontal: space.sm,
    gap: space.sm,
    alignItems: 'center',
  },
  tileIcon: {
    width: 42,
    height: 42,
    borderRadius: 21,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: colors.surfaceAlt,
  },
  tileTitle: { fontSize: 13, fontWeight: '600', color: colors.text },
  seeAll: {
    paddingHorizontal: space.md,
    paddingVertical: 6,
    borderRadius: radius.pill,
    backgroundColor: colors.surfaceAlt,
  },
  seeAllText: { fontSize: 13, fontWeight: '600', color: colors.text },
  recentRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.md,
    backgroundColor: colors.surface,
    borderRadius: radius.lg,
    padding: space.md,
  },
  recentTitle: { fontSize: 15, fontWeight: '600', color: colors.text },
}));
