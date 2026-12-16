/**
 * Hearing an answer.
 *
 * The answer arrives already cut at sentences (`speech_parts`, at most 200
 * characters each). Part one is spoken while part two is being made, so the
 * wait is for the first sentence only, never for the whole answer.
 *
 * The audio mode is left exactly as it is. The always-on recorder sets it to
 * record-and-play, and playback works in that mode; changing it here would
 * risk stopping a recording to read an answer aloud.
 *
 * If the voice is unavailable the text is still on screen: this only ever
 * adds sound to an answer, never stands between the user and it.
 */

import { createAudioPlayer, type AudioPlayer } from 'expo-audio';
import { useCallback, useEffect, useRef, useState } from 'react';

import { useApi } from '@/api/hooks';

export type SpeakingState = 'idle' | 'preparing' | 'speaking' | 'unavailable';

export function useSpokenAnswer() {
  const api = useApi();
  const [state, setState] = useState<SpeakingState>('idle');
  const runRef = useRef(0);
  const playerRef = useRef<AudioPlayer | null>(null);
  const finishRef = useRef<(() => void) | null>(null);

  const release = useCallback(() => {
    finishRef.current?.();
    finishRef.current = null;
    try {
      playerRef.current?.remove();
    } catch {
      // Already released.
    }
    playerRef.current = null;
  }, []);

  const stop = useCallback(() => {
    runRef.current += 1;
    release();
    setState('idle');
  }, [release]);

  // Leaving the screen stops the voice.
  useEffect(() => () => {
    runRef.current += 1;
    release();
  }, [release]);

  const speak = useCallback(
    async (parts: string[]) => {
      runRef.current += 1;
      release();
      const run = runRef.current;
      if (!api || parts.length === 0) {
        setState('idle');
        return;
      }
      setState('preparing');

      let next = api.speak(parts[0]);
      for (let index = 0; index < parts.length; index += 1) {
        let made;
        try {
          made = await next;
        } catch {
          if (run === runRef.current) setState('unavailable');
          return;
        }
        if (run !== runRef.current) return;
        if (index + 1 < parts.length) {
          next = api.speak(parts[index + 1]);
          // Handled when awaited; this only stops an unhandled-rejection
          // warning if the user stops before then.
          next.catch(() => undefined);
        }

        const player = createAudioPlayer(api.speechSource(made.id));
        playerRef.current = player;
        setState('speaking');
        await new Promise<void>((resolve) => {
          finishRef.current = resolve;
          const subscription = player.addListener(
            'playbackStatusUpdate',
            (status) => {
              if (status.didJustFinish) {
                subscription.remove();
                resolve();
              }
            },
          );
          player.play();
        });
        if (run !== runRef.current) return;
        release();
      }
      if (run === runRef.current) setState('idle');
    },
    [api, release],
  );

  return { state, speak, stop };
}
