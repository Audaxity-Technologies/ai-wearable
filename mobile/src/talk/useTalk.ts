/**
 * Holding a live conversation.
 *
 * The always-on recording is stopped for the length of it and started again
 * after. Left running, it would record Audaxity's own voice and tomorrow's
 * memory would hold things it said as things somebody told you.
 */

import { useQueryClient } from '@tanstack/react-query';
import { AudioModule } from 'expo-audio';
import { useCallback, useEffect, useReducer, useRef, useState } from 'react';
import { useSharedValue, withTiming } from 'react-native-reanimated';

import { liveVoice } from '../../modules/live-voice';
import { useApi } from '@/api/hooks';
import { lookAtPlan } from '@/plan/look';
import { planAnswer } from '@/plan/say';
import { captureSnapshot, nativeCapture } from '@/recording/nativeCapture';
import { proveItsYou, useLock } from '@/store/lock';
import { useSession } from '@/store/session';
import { useSettings } from '@/store/settings';

import { EMPTY, liveAddress, opening, step, type Message } from './conversation';
import { newLevels, quiet, type Levels } from './levels';

const wait = (ms: number) => new Promise<void>((done) => setTimeout(done, ms));

export function useTalk() {
  const api = useApi();
  const queries = useQueryClient();
  const baseUrl = useSettings((s) => s.baseUrl);
  const tz = useSettings((s) => s.tz);
  const seconds = useSettings((s) => s.segmentSeconds);
  const token = useSession((s) => s.token);
  const [talk, dispatch] = useReducer(step, EMPTY);
  const [speaking, setSpeaking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [paused, setPaused] = useState(false);
  const wasRecording = useRef(false);
  const starting = useRef(false);
  // Loudness lives on the UI thread: ~12 updates a second would otherwise
  // re-render the whole screen each time.
  const micLevel = useSharedValue(0);
  const voiceLevel = useSharedValue(0);
  // The same, with frequency bands, for the shader orb to read each frame.
  const levels = useRef<Levels>(newLevels());
  const [muted, setMutedState] = useState(false);

  const resume = useCallback(async () => {
    if (!wasRecording.current || !api || !nativeCapture) return;
    wasRecording.current = false;
    try {
      if (!captureSnapshot().active) {
        nativeCapture.startCapture((await api.openSession(tz)).id, seconds);
      }
      setPaused(false);
    } catch {
      setError('Your recording did not restart. Start it again from Home.');
    }
  }, [api, tz, seconds]);

  useEffect(() => {
    if (!liveVoice) return;
    const messages = liveVoice.addListener('onMessage', ({ json }) => {
      let message: Message;
      try {
        message = JSON.parse(json) as Message;
      } catch {
        return;
      }
      dispatch(message);
      if (message.type === 'plan' && api) {
        // Said aloud by way of the server, so calendar names stay out of it.
        const { id, title } = message;
        lookAtPlan(api, message)
          .then((facts) => planAnswer(message, facts, { names: false, title }))
          .then(
            (said) => liveVoice?.send?.(JSON.stringify({ type: 'plan', id, ...said })),
            () => liveVoice?.send?.(JSON.stringify({ type: 'plan', id, failed: true })),
          );
      }
      if (message.type === 'decided') {
        for (const key of ['actions', 'tasks', 'briefing', 'open-loops']) {
          void queries.invalidateQueries({ queryKey: [key] });
        }
      }
      if (message.type === 'closed') {
        micLevel.set(withTiming(0));
        voiceLevel.set(withTiming(0));
        quiet(levels.current);
        setMutedState(false);
        void queries.invalidateQueries({ queryKey: ['actions'] });
        void resume();
      }
    });
    const voice = liveVoice.addListener('onSpeaking', (e) => setSpeaking(e.speaking));
    const level = liveVoice.addListener('onLevel', (e) => {
      micLevel.set(withTiming(e.mic, { duration: 90 }));
      voiceLevel.set(withTiming(e.voice, { duration: 90 }));
      const now = levels.current;
      now.mic = [e.mic, e.micLow ?? e.mic, e.micMid ?? e.mic, e.micHigh ?? e.mic];
      now.voice = [e.voice, e.voiceLow ?? e.voice, e.voiceMid ?? e.voice, e.voiceHigh ?? e.voice];
    });
    return () => {
      messages.remove();
      voice.remove();
      level.remove();
    };
  }, [api, queries, resume, micLevel, voiceLevel]);

  // Leaving the screen ends the talk. Its `closed` arrives after this
  // screen's listener is gone, so the recording is restarted from here.
  const resumeRef = useRef(resume);
  useEffect(() => {
    resumeRef.current = resume;
  }, [resume]);
  useEffect(
    () => () => {
      liveVoice?.stop();
      void resumeRef.current();
    },
    [],
  );

  const start = useCallback(async (about?: string) => {
    if (!liveVoice || !baseUrl || !token || starting.current) return;
    starting.current = true;
    setError(null);
    try {
      const permission = await AudioModule.requestRecordingPermissionsAsync();
      if (!permission.granted) {
        setError('Allow the microphone to talk with Audaxity.');
        return;
      }
      dispatch({ type: 'start' });
      if (nativeCapture && captureSnapshot().active) {
        wasRecording.current = true;
        setPaused(true);
        nativeCapture.stopCapture();
        for (let i = 0; i < 50 && captureSnapshot().active; i++) await wait(100);
      }
      liveVoice.start(liveAddress(baseUrl), opening(token, useLock.getState().token, about));
    } catch (e) {
      dispatch({ type: 'closed', why: 'error' });
      setError(e instanceof Error ? e.message : String(e));
      void resume();
    } finally {
      starting.current = false;
    }
  }, [baseUrl, token, resume]);

  const stop = useCallback(() => liveVoice?.stop(), []);

  /** Yes or No on the card. The server checks it is still being asked. */
  const answer = useCallback((offer: string, yes: boolean) => {
    liveVoice?.send?.(JSON.stringify({ type: 'tap', offer, yes }));
  }, []);

  /** PIN or finger, then the talk goes on. */
  const vouch = useCallback(async () => {
    if (!(await proveItsYou('Then the talk goes on where it was.'))) return;
    const proof = useLock.getState().token;
    if (proof) liveVoice?.send?.(JSON.stringify({ type: 'unlock', token: proof }));
  }, []);

  /** Mute keeps the talk open; Audaxity hears silence until unmuted. */
  const setMuted = useCallback((next: boolean) => {
    if (liveVoice?.setMuted?.(next)) setMutedState(next);
  }, []);

  return {
    talk,
    speaking,
    error,
    paused,
    available: !!liveVoice,
    start,
    stop,
    answer,
    vouch,
    micLevel,
    voiceLevel,
    levels,
    muted,
    setMuted,
  };
}
