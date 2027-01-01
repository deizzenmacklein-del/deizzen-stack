import { ApiError } from '../api';

/** Clear text for every auth and App ID error. Never says "Not available". */
export function describeAuthError(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.status === 0) {
      if (err.message === 'timeout') return `The server did not answer in time. Try again in a moment. (${err.detail})`;
      return `Cannot reach the panel. If the Deizzen VPN is on, turn it off and try again — the panel cannot be reached through your own tunnel. (${err.detail})`;
    }
    if (err.status >= 500) return 'The server had a problem. Try again in a moment.';
    if (err.status === 429) return 'Too many tries. Wait a few minutes and try again.';
    switch (err.message) {
      case 'username_taken':
        return 'That username is already taken. Choose another one.';
      case 'invalid_username':
        return 'Use 3 to 30 letters, numbers, dots or underscores for the username.';
      case 'weak_password':
        return 'Use a stronger password: at least 8 characters, with letters and numbers.';
      case 'invalid_credentials':
        return 'Wrong username or password.';
      case 'invalid_name':
        return 'Enter a name with 1 to 60 characters.';
      case 'rate_limited':
        return 'Too many tries. Wait a few minutes and try again.';
      case 'invalid_id':
        return 'This App ID is not valid. Check it and try again.';
      case 'id_expired':
        return 'This App ID expired. Get a new App ID from the bot.';
      case 'id_used':
        return 'This App ID was already used. Get a new App ID from the bot.';
      case 'id_cancelled':
        return 'This App ID was cancelled by a newer one. Get the newest App ID from the bot.';
      case 'account_already_linked':
        return 'This app account is already linked to another Telegram account.';
      case 'telegram_already_linked':
        return 'This Telegram account is already linked to another app account.';
      case 'not_signed_in':
        return 'Your sign-in ended. Log in again.';
    }
    if (err.status === 401) return 'Wrong username or password.';
    return 'The server could not complete the request. Try again.';
  }
  return 'No internet or server problem. Check your connection and try again.';
}
