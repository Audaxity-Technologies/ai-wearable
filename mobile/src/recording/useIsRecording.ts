/**
 * Whether the microphone is on, readable from any screen.
 *
 * The Android capture service runs on its own, so another tab can ask it
 * directly instead of sharing the Home screen's recorder. Checked every two
 * seconds: cheap (one call into the service's own state) and quick enough
 * that the mark appears before anyone looks for it.
 */

import { useEffect, useState } from 'react';

import { captureSnapshot, nativeCapture } from './nativeCapture';

function read(): boolean {
  if (!nativeCapture) return false;
  try {
    return captureSnapshot().active === true;
  } catch {
    return false;
  }
}

export function useIsRecording(): boolean {
  const [on, setOn] = useState(read);
  useEffect(() => {
    if (!nativeCapture) return;
    const timer = setInterval(() => setOn(read()), 2000);
    return () => clearInterval(timer);
  }, []);
  return on;
}
