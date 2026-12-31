import {
  QueryClient,
  QueryClientProvider,
  focusManager,
} from '@tanstack/react-query';
import { Stack, usePathname, useRouter } from 'expo-router';
import { StatusBar } from 'expo-status-bar';
import { useCallback, useEffect, useMemo, useRef } from 'react';
import {
  BricolageGrotesque_300Light,
  BricolageGrotesque_600SemiBold,
  BricolageGrotesque_700Bold,
  BricolageGrotesque_800ExtraBold,
} from '@expo-google-fonts/bricolage-grotesque';
import {
  InstrumentSerif_400Regular,
  InstrumentSerif_400Regular_Italic,
} from '@expo-google-fonts/instrument-serif';
import {
  Inter_400Regular,
  Inter_500Medium,
  Inter_600SemiBold,
  Inter_700Bold,
} from '@expo-google-fonts/inter';
import { useFonts } from 'expo-font';
import * as SystemUI from 'expo-system-ui';
import {
  ActivityIndicator,
  AppState,
  useColorScheme,
  View,
  type AppStateStatus,
} from 'react-native';
import { SafeAreaProvider } from 'react-native-safe-area-context';

import {
  configureNotificationHandler,
  lastResponse,
  onNotificationTapped,
  readIntent,
} from '@/notifications/push';
import { hasPendingShare, onShared } from '@/../modules/share-intent';
import { phone } from '@/../modules/phone-actions';
import { liveVoice } from '@/../modules/live-voice';
import { carryOutWaiting } from '@/actions/waiting';
import { AudaxityApi } from '@/api/client';
import { LockScreen } from '@/lock/LockScreen';
import { ProveSheet } from '@/lock/ProveSheet';
import { useLockKeeper } from '@/lock/useLockKeeper';
import { isLocked, useLock } from '@/store/lock';
import { useHydrateSession, useIsSignedIn, useSession } from '@/store/session';
import { normaliseBaseUrl, useHydrateSettings, useSettings } from '@/store/settings';
import { useWakeStore } from '@/store/wake';
import { applyScheme, colors, currentScheme, font, paletteFor, themeVersion } from '@/ui/theme';

configureNotificationHandler();

/**
 * Where the stack starts, and what every other route can go back TO.
 *
 * `anchor` is the current name for this; `initialRouteName` was renamed
 * and now only logs a deprecation warning, which is worth catching before
 * it quietly stops working and the stranding bug comes back.
 *
 * Without this the root stack has no declared anchor, and any route that
 * becomes the first entry - after a reload, a deep link, or a
 * notification tap - renders with nothing beneath it. Observed exactly
 * that: the app came back on `chat` with no back arrow and no tab bar,
 * and there was no way to reach the rest of the app at all.
 */
export const unstable_settings = { anchor: '(tabs)' };

export default function RootLayout() {
  const settingsReady = useHydrateSettings();
  const sessionReady = useHydrateSession();
  const signedIn = useIsSignedIn();
  const router = useRouter();
  const armWake = useWakeStore((s) => s.arm);
  const handled = useRef(false);

  const [fontsReady] = useFonts({
    BricolageGrotesque_300Light,
    BricolageGrotesque_600SemiBold,
    BricolageGrotesque_700Bold,
    BricolageGrotesque_800ExtraBold,
    InstrumentSerif_400Regular,
    InstrumentSerif_400Regular_Italic,
    Inter_400Regular,
    Inter_500Medium,
    Inter_600SemiBold,
    Inter_700Bold,
  });

  // Light or dark: the phone's choice unless Settings overrides it. Applied
  // during render, before any screen reads a colour, and only on a change.
  const themeMode = useSettings((state) => state.themeMode);
  const systemScheme = useColorScheme();
  const scheme =
    themeMode === 'system' ? (systemScheme === 'light' ? 'light' : 'dark') : themeMode;
  if (scheme !== currentScheme() || themeVersion() === 0) applyScheme(scheme);
  useEffect(() => {
    void SystemUI.setBackgroundColorAsync(colors.bg);
  }, [scheme]);
  const sharedHandled = useRef(false);

  const client = useMemo(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: {
            retry: 1,
            staleTime: 5000,
            refetchOnWindowFocus: true,
          },
        },
      }),
    [],
  );

  /**
   * Throw away everything cached when the server address changes.
   *
   * Query keys describe WHAT was asked for, not WHO was asked. Point the
   * app at a different backend and every cached answer - and every cached
   * failure - from the old one survives under the same key.
   *
   * The failure is the half that bites. Changing the address to a working
   * server left the Record screen insisting "Cannot reach
   * http://172.20.189.12:8012", the old address, in the old error, while
   * the app was at that moment successfully uploading audio to the new
   * one. The server was fine; the error was a souvenir. Half an hour went
   * into looking for a saving bug that did not exist.
   *
   * Clearing is right rather than refetching: answers from another backend
   * are another person's data as far as this app knows, and showing them
   * for even one frame is worse than a spinner.
   */
  const baseUrl = useSettings((state) => state.baseUrl);
  const previousBaseUrl = useRef(baseUrl);
  useEffect(() => {
    if (previousBaseUrl.current !== baseUrl) {
      previousBaseUrl.current = baseUrl;
      client.clear();
    }
  }, [baseUrl, client]);

  /**
   * Make `refetchOnWindowFocus` mean something.
   *
   * React Query's focus tracking is written for the web, where it listens
   * for window focus events that do not exist here. Without this it is
   * configured, documented and inert: nothing refetches when the app comes
   * back, and a query that failed once stays failed.
   *
   * That is not theoretical. The noticings card simply did not appear
   * after the backend was restarted with the route it needed - the 404 was
   * cached, the tab never unmounted, and no amount of switching tabs would
   * retry it. Every screen in the app had the same hole.
   */
  useEffect(() => {
    const subscription = AppState.addEventListener(
      'change',
      (status: AppStateStatus) => focusManager.setFocused(status === 'active'),
    );
    return () => subscription.remove();
  }, []);

  // --- the privacy lock ---
  const lockReady = useLock((s) => s.hydrated);
  useEffect(() => {
    void useLock.getState().hydrate();
  }, []);
  const locked = useLockKeeper(client, settingsReady && sessionReady && lockReady);

  /** Go somewhere, or remember to once it is open: while it is locked there
   *  are no screens to go to. */
  const goTo = useCallback(
    (route: string, how: 'push' | 'replace' | 'navigate' = 'navigate') => {
      if (isLocked(useLock.getState())) useLock.setState({ next: route });
      else router[how](route as never);
    },
    [router],
  );

  // Opening it puts them back where they were.
  const path = usePathname();
  const lastPath = useRef(path);
  useEffect(() => {
    if (!locked) lastPath.current = path;
  }, [locked, path]);
  const wasLocked = useRef(false);
  useEffect(() => {
    if (locked) {
      if (!wasLocked.current && !useLock.getState().next && lastPath.current !== '/') {
        useLock.setState({ next: lastPath.current });
      }
      wasLocked.current = true;
      return;
    }
    if (!wasLocked.current) return;
    wasLocked.current = false;
    const next = useLock.getState().next;
    useLock.setState({ next: null });
    // Talk would open the microphone by itself; that is theirs to start.
    if (next && !next.startsWith('/talk')) {
      const timer = setTimeout(() => router.navigate(next as never), 0);
      return () => clearTimeout(timer);
    }
  }, [locked, router]);

  /**
   * A share that arrived while the app was already open.
   *
   * Android calls `onNewIntent` on the running activity rather than
   * starting a new one, so without this the share would sit in the
   * native module, unseen, until something happened to ask for it.
   *
   * The payload is NOT passed through the route. The native module holds
   * it and `/save` takes it, so the text never becomes part of a URL -
   * which would put whatever the user shared into navigation state and
   * any log that records it.
   */
  useEffect(() => {
    if (!signedIn) return;
    return onShared(() => goTo('/save', 'push'));
  }, [signedIn, goTo]);

  /**
   * ...and one that started the app from cold.
   *
   * `/save` consumes the pending share itself, so this only has to get
   * the user there. Runs once: `handled` guards the notification path
   * below for the same reason, and a share must not reopen on every
   * re-render.
   */
  useEffect(() => {
    if (!signedIn || !sessionReady || !lockReady || sharedHandled.current) return;
    sharedHandled.current = true;
    if (hasPendingShare()) goTo('/save', 'push');
  }, [signedIn, sessionReady, lockReady, goTo]);

  /**
   * Notifications without a push service: the phone asks the server itself.
   *
   * Android's job does it every 15 minutes or so with the app closed. While
   * this is running, which includes every recording, it is twice a minute.
   */
  const token = useSession((state) => state.token);
  useEffect(() => {
    if (!settingsReady || !sessionReady || !phone) return;
    const actions = phone;
    if (!token || !baseUrl) {
      actions.stopNotices();
      return;
    }
    actions.watchNotices(normaliseBaseUrl(baseUrl), token);
    const check = () => void actions.checkNotices().catch(() => undefined);
    check();
    const timer = setInterval(check, 30_000);
    return () => clearInterval(timer);
  }, [settingsReady, sessionReady, token, baseUrl]);

  // What was approved out loud, set here once the talk is over; or on
  // opening the app, if it was closed before that could happen.
  useEffect(() => {
    if (!settingsReady || !sessionReady || !token || !baseUrl || locked || !lockReady) return;
    const api = new AudaxityApi(normaliseBaseUrl(baseUrl), token);
    const run = () => void carryOutWaiting(api).then(() => client.invalidateQueries({ queryKey: ['actions'] }));
    run();
    const opened = AppState.addEventListener('change', (state) => {
      if (state === 'active') run();
    });
    const talked = liveVoice?.addListener('onMessage', ({ json }) => {
      if (json.includes('"closed"')) run();
    });
    return () => {
      opened.remove();
      talked?.remove();
    };
  }, [settingsReady, sessionReady, lockReady, token, baseUrl, locked, client]);

  // A notification tapped while the app was closed is delivered here.
  useEffect(() => {
    if (!settingsReady || !sessionReady || !lockReady || handled.current) return;
    handled.current = true;
    void (async () => {
      const intent = readIntent(await lastResponse());
      if (!intent) return;
      if (intent.armRecording) {
        // Opens Record with the reason shown. It does NOT start recording:
        // the user's tap on the record button is the consent.
        armWake(intent.reason ?? 'Someone asked you to start recording.');
        goTo('/', 'replace');
      } else if (intent.route) {
        goTo(intent.route, 'replace');
      }
    })();
  }, [settingsReady, sessionReady, lockReady, goTo, armWake]);

  // And one tapped while the app is already open.
  useEffect(() => {
    return onNotificationTapped((intent) => {
      if (intent.armRecording) {
        armWake(intent.reason ?? 'Someone asked you to start recording.');
        goTo('/');
      } else if (intent.route) {
        goTo(intent.route);
      }
    });
  }, [goTo, armWake]);

  if (!settingsReady || !sessionReady || !lockReady || !fontsReady) {
    return (
      <View
        style={{ flex: 1, backgroundColor: colors.bg, justifyContent: 'center' }}
      >
        <ActivityIndicator color={colors.accent} />
      </View>
    );
  }

  return (
    <SafeAreaProvider>
      <QueryClientProvider client={client}>
        <StatusBar style={scheme === 'dark' ? 'light' : 'dark'} />
        {/* Instead of the screens, not over them: nothing of theirs is left
            to show through, be read aloud or be reached by going back. */}
        {locked ? <LockScreen key={`lock-${scheme}`} /> : (
        <Stack
          // A new key per theme remounts every screen, so each one redraws
          // from the new colours (see `themed` in ui/theme). It must come
          // from `scheme`, a value React tracks: the compiler caches JSX
          // built from plain function calls, so a key from
          // `themeVersion()` never changed and the switch half-applied.
          key={`theme-${scheme}`}
          screenOptions={{
            headerStyle: { backgroundColor: paletteFor(scheme).bg },
            headerTintColor: paletteFor(scheme).text,
            headerTitleStyle: { fontFamily: font.displayMedium, fontSize: 19 },
            contentStyle: { backgroundColor: paletteFor(scheme).bg },
            headerShadowVisible: false,
            animation: 'slide_from_right',
          }}
        >
          <Stack.Protected guard={signedIn}>
            <Stack.Screen name="(tabs)" options={{ headerShown: false }} />
            <Stack.Screen
              name="conversation/[id]"
              options={{ title: 'Conversation' }}
            />
            <Stack.Screen name="memory" options={{ title: 'Memory' }} />
            <Stack.Screen
              name="loops"
              options={{ title: 'Open loops' }}
            />
            <Stack.Screen name="people" options={{ title: 'People' }} />
            <Stack.Screen name="you" options={{ title: 'Your profile' }} />
            <Stack.Screen name="profile" options={{ title: 'About you' }} />
            <Stack.Screen name="recall" options={{ title: 'Recall' }} />
            <Stack.Screen
              name="changes"
              options={{ title: 'What keeps changing' }}
            />
            <Stack.Screen name="recap" options={{ title: 'The day' }} />
            <Stack.Screen name="review" options={{ title: 'Your week' }} />
            {/* Was never declared, which is how it ended up stranding the
                app: an undeclared route still renders, just with no title
                and no place in the stack. */}
            <Stack.Screen name="chat" options={{ title: 'Chat' }} />
            <Stack.Screen name="talk" options={{ title: 'Talk', headerShown: false }} />
            <Stack.Screen name="saved" options={{ title: 'Saved' }} />
            <Stack.Screen
              name="brief/[id]"
              options={{ title: 'Before you meet' }}
            />
            <Stack.Screen name="plan-item" options={{ title: 'Plan' }} />
            <Stack.Screen name="save" options={{ title: 'Save this' }} />
            <Stack.Screen name="import" options={{ title: 'Add a call' }} />
            <Stack.Screen name="calls" options={{ title: 'Phone calls' }} />
            <Stack.Screen name="privacy" options={{ title: 'Privacy lock' }} />
            <Stack.Screen name="voice" options={{ title: 'Your voice' }} />
            <Stack.Screen name="help" options={{ title: 'How to use Audaxity' }} />
            <Stack.Screen
              name="welcome"
              options={{ headerShown: false, animation: 'fade', gestureEnabled: false }}
            />
          </Stack.Protected>

          <Stack.Protected guard={!signedIn}>
            <Stack.Screen name="sign-in" options={{ headerShown: false }} />
          </Stack.Protected>

          {/* Settings stays reachable signed out: you need it to point the
              app at a server before you can sign in at all. */}
          <Stack.Screen name="settings" options={{ title: 'Settings' }} />
        </Stack>
        )}
        {locked ? null : <ProveSheet key={`prove-${scheme}`} />}
      </QueryClientProvider>
    </SafeAreaProvider>
  );
}
