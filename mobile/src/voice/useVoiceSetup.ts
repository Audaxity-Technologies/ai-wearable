/**
 * Teaching the app your voice: one tap, three lines read aloud, done.
 *
 * Each line ends by itself (see `ear`), the next one starts by itself, and
 * the three are sent together at the end. If one was no good, only that one
 * is asked for again.
 */

import { AudioModule, RecordingPresets, useAudioRecorder } from 'expo-audio';
import { useCallback, useEffect, useRef, useState } from 'react';
import { AppState } from 'react-native';
import { useSharedValue } from 'react-native-reanimated';

import { useVoiceEnrol, useVoiceStatus } from '@/api/hooks';
import { newLevels, quiet } from '@/talk/levels';
import { badLine, hear, howFull, newEar, plainReason } from './ear';

/** About seven seconds each, and easy to say. */
export const LINES = [
  'Hi, this is my voice. I am teaching it to Audaxity, so it knows which promises are mine.',
  'I like my tea hot and my mornings slow, and I always forget where I kept my keys.',
  'This weekend I want to sleep in, call my family, and finally clean my desk.',
];

const TICK_MS = 100;
/** Long enough to see the tick and find the next line. */
const BETWEEN_MS = 900;

export type VoicePhase = 'ready' | 'listening' | 'got-it' | 'saving' | 'saved';

interface Clip {
  uri: string;
  durationS: number;
}

export function useVoiceSetup() {
  const recorder = useAudioRecorder({ ...RecordingPresets.HIGH_QUALITY, isMeteringEnabled: true });
  const status = useVoiceStatus();
  const { mutateAsync: enrol } = useVoiceEnrol();

  const [phase, setPhase] = useState<VoicePhase>('ready');
  const [line, setLine] = useState(0);
  const [hint, setHint] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  /** The recordings are fine; it was the sending that failed. */
  const [unsent, setUnsent] = useState(false);

  /** 0..3: lines done, plus how much of this one has been heard. */
  const filled = useSharedValue(0);
  const levels = useRef(newLevels());
  const clips = useRef<(Clip | null)[]>(LINES.map(() => null));
  /** Raised to stop whatever is running; each run checks its own number. */
  const run = useRef(0);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  /** `listen`, for the line after this one. */
  const listenTo = useRef<(index: number) => void>(() => undefined);

  const halt = useCallback(() => {
    run.current += 1;
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
    quiet(levels.current);
  }, []);

  const save = useCallback(async () => {
    setPhase('saving');
    setUnsent(false);
    try {
      await enrol(clips.current.filter((clip): clip is Clip => clip !== null));
      clips.current = LINES.map(() => null);
      setPhase('saved');
    } catch (e) {
      const message = e instanceof Error ? e.message : String(e);
      const bad = badLine(message, LINES.length);
      if (bad !== null) {
        clips.current[bad] = null;
        setLine(bad);
        filled.set(bad);
      } else if (/did not sound like the same person/.test(message)) {
        clips.current = LINES.map(() => null);
        setLine(0);
        filled.set(0);
      } else {
        setUnsent(true);
      }
      setError(plainReason(message));
      setPhase('ready');
    }
  }, [enrol, filled]);

  const listen = useCallback(
    async (index: number) => {
      halt();
      const mine = run.current;
      const stale = () => run.current !== mine;
      const stopRecorder = async () => {
        try {
          await recorder.stop();
        } catch {
          // Already stopped.
        }
      };
      setError(null);
      setHint(null);
      setUnsent(false);
      setLine(index);
      filled.set(index);
      try {
        if (!(await AudioModule.requestRecordingPermissionsAsync()).granted) {
          setError('Allow the microphone, then try again. You can also skip this.');
          setPhase('ready');
          return;
        }
        if (stale()) return;
        await recorder.prepareToRecordAsync();
        if (stale()) return;
        recorder.record();
      } catch {
        // Most often a talk is being recorded and holds the microphone.
        setError('The microphone is busy. Stop any recording or call first.');
        setPhase('ready');
        return;
      }
      setPhase('listening');

      const ear = newEar();
      let last = Date.now();
      const tick = async () => {
        if (stale()) return;
        const now = Date.now();
        const db = recorder.getStatus().metering;
        // Never more than a second at once: a phone that slept heard nothing.
        const heard = hear(ear, db, Math.min(1, (now - last) / 1000));
        last = now;
        const loud = db === undefined ? 0 : Math.min(1, Math.max(0, (db + 50) / 40));
        levels.current.mic = [loud, loud, loud, loud * 0.7];
        filled.set(index + howFull(ear));
        setHint(heard === 'too-quiet' ? 'I can’t hear you. Come a bit closer.' : null);
        if (heard === 'listening' || heard === 'too-quiet') {
          timer.current = setTimeout(() => void tick(), TICK_MS);
          return;
        }

        quiet(levels.current);
        await stopRecorder();
        if (stale()) return;
        const uri = recorder.uri;
        if (heard === 'nothing' || !uri) {
          filled.set(index);
          setHint(null);
          setError('I didn’t hear anything. Hold the phone closer and try again.');
          setPhase('ready');
          return;
        }
        clips.current[index] = { uri, durationS: Math.floor(ear.elapsed) };
        filled.set(index + 1);
        const next = clips.current.findIndex((clip) => clip === null);
        if (next === -1) {
          await save();
          return;
        }
        setPhase('got-it');
        timer.current = setTimeout(() => listenTo.current(next), BETWEEN_MS);
      };
      timer.current = setTimeout(() => void tick(), TICK_MS);
    },
    [recorder, filled, halt, save],
  );

  useEffect(() => {
    listenTo.current = (index) => void listen(index);
  }, [listen]);

  const start = useCallback(() => {
    const next = clips.current.findIndex((clip) => clip === null);
    if (next === -1) void save();
    else void listen(next);
  }, [listen, save]);

  /** Stop listening. What was already heard is kept for when they return. */
  const pause = useCallback(() => {
    halt();
    void recorder.stop().catch(() => undefined);
    const next = clips.current.findIndex((clip) => clip === null);
    filled.set(next === -1 ? LINES.length : next);
    setHint(null);
    setPhase((now) => (now === 'listening' || now === 'got-it' ? 'ready' : now));
  }, [halt, recorder, filled]);

  const active = phase === 'listening' || phase === 'got-it';
  // Never listening behind another app, or after the screen has gone.
  useEffect(() => {
    if (!active) return;
    const sub = AppState.addEventListener('change', (state) => {
      if (state === 'background') pause();
    });
    return () => sub.remove();
  }, [active, pause]);
  useEffect(() => halt, [halt]);

  const known = phase === 'saved' || (phase === 'ready' && status.data?.enrolled === true);
  return {
    phase,
    line,
    hint,
    error,
    unsent,
    active,
    filled,
    levels,
    known,
    /** Some lines are already done, so it is "go on" and not "start". */
    begun: line > 0,
    unavailable: status.data?.provider_ready === false,
    advice: status.data?.quality === 'weak' ? status.data.advice : undefined,
    start,
    pause,
  };
}

export type VoiceSetup = ReturnType<typeof useVoiceSetup>;
