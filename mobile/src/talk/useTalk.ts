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

import { liveVoice } from '../../modules/live-voice';
import { useApi } from '@/api/hooks';
import { captureSnapshot, nativeCapture } from '@/recording/nativeCapture';
import { useSession } from '@/store/session';
import { useSettings } from '@/store/settings';

import { EMPTY, liveAddress, step, type Message } from './conversation';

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
      if (message.type === 'closed') {
        void queries.invalidateQueries({ queryKey: ['actions'] });
        void resume();
      }
    });
    const voice = liveVoice.addListener('onSpeaking', (e) => setSpeaking(e.speaking));
    return () => {
      messages.remove();
      voice.remove();
    };
  }, [queries, resume]);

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

  const start = useCallback(async () => {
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
      liveVoice.start(liveAddress(baseUrl), token);
    } catch (e) {
      dispatch({ type: 'closed', why: 'error' });
      setError(e instanceof Error ? e.message : String(e));
      void resume();
    } finally {
      starting.current = false;
    }
  }, [baseUrl, token, resume]);

  const stop = useCallback(() => liveVoice?.stop(), []);

  return { talk, speaking, error, paused, available: !!liveVoice, start, stop };
}
