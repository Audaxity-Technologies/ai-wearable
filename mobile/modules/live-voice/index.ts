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
};

declare class LiveVoiceModule extends NativeModule<Events> {
  /** Needs the microphone permission. False if a talk is already open. */
  start(url: string, token: string): boolean;
  stop(): void;
}

export const liveVoice = requireOptionalNativeModule<LiveVoiceModule>(
  'AudaxityLiveVoice',
);
