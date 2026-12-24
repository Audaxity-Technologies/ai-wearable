/**
 * Browser only: let the orb hear the microphone.
 *
 * Live talking needs the Android app, so in a browser the Talk screen cannot
 * hold a conversation. It can still show the orb reacting to a real voice:
 * this opens the microphone, measures it with the Web Audio analyser, and
 * writes the same loudness and bands the phone would report. Nothing is
 * recorded and nothing leaves the page.
 */

import { useCallback, useEffect, useRef, useState, type RefObject } from 'react';
import { Platform } from 'react-native';

import { quiet, type Levels } from './levels';

const clamp = (v: number) => Math.min(1, Math.max(0, v));

export function useMicPreview(levels: RefObject<Levels>) {
  const [on, setOn] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const close = useRef<(() => void) | null>(null);

  const stop = useCallback(() => {
    close.current?.();
    close.current = null;
    quiet(levels.current);
    setOn(false);
  }, [levels]);

  const start = useCallback(async () => {
    if (Platform.OS !== 'web' || close.current) return;
    setError(null);
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const context = new AudioContext();
      const analyser = context.createAnalyser();
      analyser.fftSize = 1024;
      analyser.smoothingTimeConstant = 0.4;
      context.createMediaStreamSource(stream).connect(analyser);
      const bins = new Uint8Array(analyser.frequencyBinCount);
      const wave = new Float32Array(analyser.fftSize);
      const perBin = context.sampleRate / analyser.fftSize;
      const band = (fromHz: number, toHz: number) => {
        const a = Math.max(1, Math.floor(fromHz / perBin));
        const b = Math.min(bins.length - 1, Math.floor(toHz / perBin));
        let sum = 0;
        for (let i = a; i <= b; i++) sum += bins[i];
        return sum / (255 * (b - a + 1));
      };
      let frame = 0;
      const read = () => {
        analyser.getByteFrequencyData(bins);
        analyser.getFloatTimeDomainData(wave);
        let sum = 0;
        for (let i = 0; i < wave.length; i++) sum += wave[i] * wave[i];
        const rms = Math.sqrt(sum / wave.length);
        const db = rms > 0 ? 20 * Math.log10(rms) : -100;
        const mic = levels.current.mic;
        mic[0] = clamp((db + 50) / 40);
        mic[1] = clamp((band(60, 300) - 0.35) / 0.5);
        mic[2] = clamp((band(300, 2000) - 0.25) / 0.5);
        mic[3] = clamp((band(2000, 8000) - 0.12) / 0.45);
        frame = requestAnimationFrame(read);
      };
      read();
      close.current = () => {
        cancelAnimationFrame(frame);
        stream.getTracks().forEach((track) => track.stop());
        void context.close();
      };
      setOn(true);
    } catch {
      setError('Allow the microphone in your browser to see the orb react.');
    }
  }, [levels]);

  useEffect(() => () => close.current?.(), []);

  return { on, error, start, stop, supported: Platform.OS === 'web' };
}
