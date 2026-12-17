export interface EnvInfo {
  pythonOk: boolean;
  playwrightOk: boolean;
  requestsOk: boolean;
  chromiumPath: string;
}

export interface CookiesSummary {
  exists: boolean;
  count: number;
  hasPrSocial: boolean;
  hasInstagramSession: boolean;
  updatedAt: string | null;
}

export interface LedgerStats {
  total: number;
  completed: number;
  failed: number;
  reviewing: number;
  rejected: number;
  skipped: number;
  earned: number;
  pending: number;
}

export interface LedgerRow {
  id: number;
  created_at: string;
  network: string;
  action: string;
  target: string;
  account: string;
  reward: number;
  status: string;
  detail: string;
  duration_sec: number;
}

export interface BotStatus {
  state?: string;
  reason?: string;
  when?: string;
  done?: number;
  failed?: number;
  reviewing?: number;
  earned?: number;
  open_tasks?: number;
  instagram?: string;
  last_task?: string;
  waiting_for?: number;
}

export interface SupervisorInfo {
  desiredRunning: boolean;
  dryRun: boolean;
  running: boolean;
  pid: number | null;
  startedAt: number | null;
  restarts: number;
  lastExitCode: number | null;
  lastError: string;
}

export interface OverviewResponse {
  env: EnvInfo;
  configProblems: string[];
  cookies: CookiesSummary;
  status: BotStatus | null;
  ledger: {
    stats: LedgerStats;
    recent: LedgerRow[];
  };
  supervisor: SupervisorInfo;
  awaitingCodeFile: boolean;
  logs: string[];
}

export interface SequenceAnalysisReport {
  id?: string;
  headline: string;
  rootCause: string;
  nextAction: string;
  stepsOrder: string;
  recommendedCommand: "none" | "resume" | "reconcile" | "doctor" | "restart" | "update_sessionid";
  engineState: string;
  createdAt?: string;
}

export interface RemoteInputRect {
  x: number;
  y: number;
  w: number;
  h: number;
  type: "password" | "email" | "text" | string;
}

export interface RemoteLoginSnapshot {
  image: string;
  url: string;
  width: number;
  height: number;
  cookieCount: number;
  hasPrSocial: boolean;
  hasInstagramSession: boolean;
  inputRects?: RemoteInputRect[];
  focusedInput?: boolean;
  focusedInputType?: string;
  focusedInputLabel?: string;
}

export interface SessionVaultMeta {
  exists: boolean;
  cookieCount: number;
  hasPrSocial: boolean;
  hasInstagramSession: boolean;
  updatedAt: string | null;
}

export interface BotConfig {
  state_dir: string;
  browser: {
    headless: boolean;
    executable_path: string;
    proxy: string;
    user_agent: string;
    locale: string;
    timezone: string;
    slow_mo_ms: number;
    cookies_file: string;
    seed_mode: string;
  };
  prsocial: {
    base_url: string;
    username: string;
    password: string;
    totp_secret: string;
    login_path: string;
    tasks_path: string;
    language: string;
  };
  instagram: {
    base_url: string;
    username: string;
    password: string;
    totp_secret: string;
    max_follows_per_hour: number;
  };
  runner: {
    networks: string[];
    max_tasks: number;
    max_duration_min: number;
    min_reward: number;
    delay_min_sec: number;
    delay_max_sec: number;
    verify_timeout_sec: number;
    verify_poll_sec: number;
    action_timeout_sec: number;
    max_consecutive_errors: number;
    dry_run: boolean;
    like_after_follow: boolean;
    wait_when_restricted: boolean;
    restricted_poll_sec: number;
    review_grace_sec: number;
    ig_retry_sec: number;
    confirm_without_instagram: boolean;
    idle_poll_sec: number;
    idle_max_sec: number;
  };
  notify: {
    telegram_token: string;
    telegram_chat_id: string;
  };
}
