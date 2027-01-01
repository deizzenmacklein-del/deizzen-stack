export interface MeData {
  tg_id: number | null;
  first_name: string;
  username: string;
  status: string;
  tier: 'free' | 'premium' | 'owner';
  plan: string;
  days_left: number;
  subscription_active: boolean;
  app_username?: string;
  linked?: boolean;
  approved?: boolean;
}

export interface StatsData {
  server_count: number;
  active_accounts: number;
  total_accounts: number;
  online_users: number;
}

export interface HealthData {
  score_percent: number;
  checks_passed: number;
  checks_total: number;
  server_up: boolean;
  speed_mbps: number | null;
}
