import Constants from 'expo-constants';
import * as Updates from 'expo-updates';

export const REPO_OWNER = 'deizzenmacklein-del';
export const REPO_NAME = 'deizzen-stack-android';
export const PREVIEW_BRANCH = 'preview';

/** Public manifest written by the update workflow. It contains no secrets. */
export const MANIFEST_URL = `https://raw.githubusercontent.com/${REPO_OWNER}/${REPO_NAME}/${PREVIEW_BRANCH}/update-manifest.json`;
export const RELEASES_URL = `https://github.com/${REPO_OWNER}/${REPO_NAME}/releases/latest`;

export const APP_VERSION: string = Constants.expoConfig?.version || '1.0.0';
export const RUNTIME_VERSION: string =
  Updates.runtimeVersion || String(Constants.expoConfig?.runtimeVersion || '1.0.0');
export const CHANNEL: string = Updates.channel || 'preview';

export type Stage = 'checking' | 'downloading';

export type UpdateOutcome =
  | { kind: 'updated'; runtimeVersion: string }
  | { kind: 'up-to-date'; version: string; runtimeVersion: string }
  | { kind: 'incompatible'; currentRuntime: string; requiredRuntime: string }
  | { kind: 'unavailable' }
  | { kind: 'error'; message: string };

type UpdateManifest = { runtimeVersion?: string; version?: string };

function compareVersions(a: string, b: string): number {
  const pa = a.split(/[^0-9]+/).filter(Boolean).map(Number);
  const pb = b.split(/[^0-9]+/).filter(Boolean).map(Number);
  const len = Math.max(pa.length, pb.length);
  for (let i = 0; i < len; i += 1) {
    const d = (pa[i] ?? 0) - (pb[i] ?? 0);
    if (d !== 0) return d < 0 ? -1 : 1;
  }
  return 0;
}

async function fetchLatestManifest(): Promise<UpdateManifest | null> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 8000);
  try {
    const res = await fetch(`${MANIFEST_URL}?t=${Date.now()}`, {
      signal: controller.signal,
      headers: { 'Cache-Control': 'no-cache' },
    });
    if (!res.ok) return null;
    return (await res.json()) as UpdateManifest;
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
  }
}

/**
 * Check for an over-the-air update. If one exists, download it and restart
 * the app with it. If the newest published update needs a newer native
 * runtime than this APK has, report `incompatible` and do not download.
 */
export async function checkForUpdates(onStage?: (stage: Stage) => void): Promise<UpdateOutcome> {
  if (!Updates.isEnabled) {
    return { kind: 'unavailable' };
  }

  const currentRuntime = RUNTIME_VERSION;
  onStage?.('checking');

  // The published manifest tells us which native runtime the newest update needs.
  const remote = await fetchLatestManifest();
  if (remote?.runtimeVersion && compareVersions(remote.runtimeVersion, currentRuntime) > 0) {
    return {
      kind: 'incompatible',
      currentRuntime,
      requiredRuntime: remote.runtimeVersion,
    };
  }

  try {
    const check = await Updates.checkForUpdateAsync();
    const isRollback = check.isRollBackToEmbedded;
    if (!check.isAvailable && !isRollback) {
      return { kind: 'up-to-date', version: APP_VERSION, runtimeVersion: currentRuntime };
    }

    onStage?.('downloading');
    const fetched = await Updates.fetchUpdateAsync();
    if (!fetched.isNew && !fetched.isRollBackToEmbedded) {
      return { kind: 'up-to-date', version: APP_VERSION, runtimeVersion: currentRuntime };
    }

    await Updates.reloadAsync();
    return { kind: 'updated', runtimeVersion: currentRuntime };
  } catch (err) {
    const message = err instanceof Error ? err.message : String(err);
    return { kind: 'error', message };
  }
}
