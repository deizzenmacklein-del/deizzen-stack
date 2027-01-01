import * as Notifications from 'expo-notifications';
import * as SecureStore from 'expo-secure-store';
import Constants from 'expo-constants';
import { Platform } from 'react-native';
import { registerPushToken, unregisterPushToken } from './api';

export type PushStatus = 'idle' | 'checking' | 'on' | 'denied' | 'unsupported' | 'error';
export type PushResult = { status: PushStatus; message: string };

const DEVICE_KEY = 'push_device_id';
const TOKEN_KEY = 'push_expo_token';

const CHANNELS: { id: string; name: string; description: string }[] = [
  { id: 'payments', name: 'Payment decisions', description: 'Order, renew and top-up decisions' },
  { id: 'expiry', name: 'Account expiry', description: 'Account or plan ends soon, or has ended' },
  { id: 'data', name: 'Data alerts', description: 'Data is almost finished or finished' },
  { id: 'announcements', name: 'Announcements', description: 'Messages from DEIZZEN' },
];

let configured = false;

// Show alerts while the app is open too.
Notifications.setNotificationHandler({
  handleNotification: async () => ({
    shouldShowBanner: true,
    shouldShowList: true,
    shouldPlaySound: true,
    shouldSetBadge: false,
  }),
});

async function randomId(): Promise<string> {
  const bytes = new Uint8Array(12);
  for (let i = 0; i < bytes.length; i += 1) bytes[i] = Math.floor(Math.random() * 256);
  return Array.from(bytes)
    .map((b) => b.toString(16).padStart(2, '0'))
    .join('');
}

async function getDeviceId(): Promise<string> {
  try {
    const saved = await SecureStore.getItemAsync(DEVICE_KEY);
    if (saved) return saved;
  } catch {
    // ignore
  }
  const id = await randomId();
  try {
    await SecureStore.setItemAsync(DEVICE_KEY, id);
  } catch {
    // ignore
  }
  return id;
}

export function configurePush(): void {
  if (configured) return;
  configured = true;
  if (Platform.OS !== 'android') return;
  for (const ch of CHANNELS) {
    Notifications.setNotificationChannelAsync(ch.id, {
      name: ch.name,
      description: ch.description,
      importance: Notifications.AndroidImportance.HIGH,
      sound: 'default',
      vibrationPattern: [0, 250, 200, 250],
      lockscreenVisibility: Notifications.AndroidNotificationVisibility.PUBLIC,
    }).catch(() => {});
  }
}

function projectId(): string {
  const extra = Constants.expoConfig?.extra as { eas?: { projectId?: string } } | undefined;
  return extra?.eas?.projectId || '';
}

/**
 * Ask for notification permission, get the Expo push token and save it on the
 * server for the signed-in app account. Never throws.
 */
export async function enablePush(authToken: string): Promise<PushResult> {
  configurePush();
  try {
    const current = await Notifications.getPermissionsAsync();
    let status = current.status;
    if (status !== 'granted') {
      const asked = await Notifications.requestPermissionsAsync();
      status = asked.status;
    }
    if (status !== 'granted') {
      return { status: 'denied', message: 'Notifications are blocked. Allow them in phone Settings, then try again.' };
    }
    const pid = projectId();
    if (!pid) {
      return { status: 'unsupported', message: 'Phone alerts need a newer app build.' };
    }
    let pushToken = '';
    try {
      const got = await Notifications.getExpoPushTokenAsync({ projectId: pid });
      pushToken = got.data;
    } catch {
      return {
        status: 'unsupported',
        message: 'Phone alerts are not set up in this app build yet. Add google-services.json and install the new APK.',
      };
    }
    if (!pushToken) {
      return { status: 'error', message: 'Could not get the phone alert address. Try again.' };
    }
    const deviceId = await getDeviceId();
    await registerPushToken(authToken, pushToken, deviceId, Platform.OS);
    try {
      await SecureStore.setItemAsync(TOKEN_KEY, pushToken);
    } catch {
      // ignore
    }
    return { status: 'on', message: 'Phone alerts are on.' };
  } catch {
    return { status: 'error', message: 'Could not turn on phone alerts. Try again.' };
  }
}

/** Stop phone alerts for this device (used on sign out). Never throws. */
export async function disablePush(authToken: string): Promise<void> {
  try {
    let pushToken = '';
    try {
      pushToken = (await SecureStore.getItemAsync(TOKEN_KEY)) || '';
    } catch {
      pushToken = '';
    }
    if (!pushToken) return;
    await unregisterPushToken(authToken, pushToken);
    try {
      await SecureStore.deleteItemAsync(TOKEN_KEY);
    } catch {
      // ignore
    }
  } catch {
    // never block sign out
  }
}
