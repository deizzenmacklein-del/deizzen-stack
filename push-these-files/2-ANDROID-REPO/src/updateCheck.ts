import { useCallback, useState } from 'react';
import { checkForUpdates, UpdateOutcome } from './updates';

export type UpdateStatus =
  | { state: 'idle' }
  | { state: 'checking' }
  | { state: 'downloading' }
  | { state: 'done'; outcome: UpdateOutcome };

export function outcomeText(outcome: UpdateOutcome): { text: string; tone: 'ok' | 'warn' | 'info' } {
  switch (outcome.kind) {
    case 'up-to-date':
      return { text: `You have the latest update. Version ${outcome.version}.`, tone: 'ok' };
    case 'updated':
      return { text: 'Update installed. The app is restarting…', tone: 'ok' };
    case 'incompatible':
      return {
        text: `The newest update needs a newer APK (native runtime ${outcome.requiredRuntime}). Your APK has runtime ${outcome.currentRuntime}. Install the new APK from GitHub Releases.`,
        tone: 'warn',
      };
    case 'unavailable':
      return {
        text: 'Updates work only in the installed APK. This is a development or Expo Go session.',
        tone: 'info',
      };
    case 'error':
      return { text: `Could not check for updates. Check your connection and try again. (${outcome.message})`, tone: 'warn' };
  }
}

export function useUpdateCheck() {
  const [status, setStatus] = useState<UpdateStatus>({ state: 'idle' });
  const busy = status.state === 'checking' || status.state === 'downloading';

  const onCheck = useCallback(async () => {
    if (busy) return;
    setStatus({ state: 'checking' });
    const outcome = await checkForUpdates((stage) => {
      setStatus({ state: stage === 'downloading' ? 'downloading' : 'checking' });
    });
    setStatus({ state: 'done', outcome });
  }, [busy]);

  return { status, busy, onCheck };
}
