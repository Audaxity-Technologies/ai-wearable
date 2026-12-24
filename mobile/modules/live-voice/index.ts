/**
 * The live conversation's microphone, speaker and socket. See the Kotlin
 * module. Null on iOS, web and older installed builds.
 */

import { requireOptionalNativeModule, type NativeModule } from 'expo-modules-core';

type Events = {
  /** One JSON message: the server's own, or `closed` from the phone. */
  onMessage: (event: { json: string }) => void;
  /** Whether Audaxity's voice is coming out of the speaker. */
  onSpeaking: (event: { speaking: boolean }) => void;
  /**
   * What the microphone and Audaxity's voice sound like, ~12 a second: the
   * loudness of each and its low, mid and high bands, all 0..1.
   */
  onLevel: (event: {
    mic: number;
    micLow: number;
    micMid: number;
    micHigh: number;
    voice: number;
    voiceLow: number;
    voiceMid: number;
    voiceHigh: number;
  }) => void;
};

declare class LiveVoiceModule extends NativeModule<Events> {
  /** Needs the microphone permission. False if a talk is already open.
   *  `opening` is the first message, as JSON: the token and what we can do. */
  start(url: string, opening: string): boolean;
  /** One JSON message to the server. False if no talk is open. */
  send(json: string): boolean;
  stop(): void;
  /** Send silence in place of the microphone. False if no talk is open. */
  setMuted(muted: boolean): boolean;
}

export const liveVoice = requireOptionalNativeModule<LiveVoiceModule>(
  'AudaxityLiveVoice',
);
