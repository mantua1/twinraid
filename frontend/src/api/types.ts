// Antworttypen der REST-API (Spiegel von backend/src/twinraid/web/schemas.py und shared/status.py).

export const RESOURCE_STATES = ["online", "offline", "starting", "stopping", "unknown"] as const;
export type ResourceState = (typeof RESOURCE_STATES)[number];

// Feste Liste von Ursachen (Konzept 3.5 und 4.1).
export const STATUS_REASONS = [
  "unreachable",
  "runs_here",
  "target_offline",
  "target_starting",
  "watch_connecting",
  "watch_interrupted",
  "ssh_key_missing",
  "ssh_host_untrusted",
  "ssh_host_key_mismatch",
  "ssh_auth_failed",
  "ssh_unreachable",
  "ssh_denied",
  "ssh_failed",
  "guard_outdated",
  "vm_not_configured",
  "vm_not_found",
  "vm_service_unavailable",
  "vm_paused",
  "vm_suspended",
  "vm_crashed",
] as const;
export type StatusReason = (typeof STATUS_REASONS)[number];

// Feste Hinweise zu den Kacheln, ab v0.4.3 (Konzept 3.5 und 4.1).
export const STATUS_NOTICES = [
  "target_connect_plugin",
  "target_flash_backup",
  // Ab v1.0.0: Das Boot-Medium von Groß ist als Freigabe „flash“ im Netz.
  "target_flash_share",
  "vm_name_mismatch",
  // Kachel Klein, ab v0.5.0 (Konzept 3.6).
  "source_connect_plugin",
  "source_flash_backup",
  // Ab v0.6.1: Das Boot-Medium von Klein ist als Freigabe „flash“ im Netz.
  "source_flash_share",
  "source_guard_allows_self",
  // Kachel Groß, ab v0.5.1: keine Grenze für den ZFS-Cache eingetragen (Konzept 3.5).
  "target_arc_unlimited",
  // Kachel Klein, ab v0.5.2: gehaltene Basis fehlt oder ist veraltet (Konzept 3.6).
  "source_base_hold_missing",
  "source_snapshot_interval_test",
  // Kachel Klein, ab v0.5.4: twinraid.yaml oder /config ungeschützt (Konzept 6.1).
  "config_writable",
] as const;
export type StatusNotice = (typeof STATUS_NOTICES)[number];

export type RunMode = "mock" | "real";

// Wächter auf Klein, ab v0.5.0 (Konzept 3.6); Spiegel von backend/src/twinraid/shared/source_guard.py.
export const GUARD_STATES = [
  "active",
  "not_mounted",
  "inactive",
  "error",
  "misconfigured",
  "invalid_status",
] as const;
export type GuardState = (typeof GUARD_STATES)[number];

export const GUARD_SETUP_PROBLEMS = [
  "state_not_mounted",
  "request_not_mounted",
  "state_writable",
  "request_read_only",
  "request_is_directory",
  "request_not_regular",
] as const;
export type GuardSetupProblem = (typeof GUARD_SETUP_PROBLEMS)[number];

export const GUARD_STATUS_PROBLEMS = [
  "not_regular",
  "unreadable",
  "too_large",
  "bad_json",
  "schema",
  "protocol_mismatch",
  "heartbeat_future",
] as const;
export type GuardStatusProblem = (typeof GUARD_STATUS_PROBLEMS)[number];

export const GUARD_ERRORS = [
  "config_invalid",
  "misconfigured",
  "request_not_a_file",
  "state_lost",
  "docker_unavailable",
] as const;
export type GuardError = (typeof GUARD_ERRORS)[number];

export const GUARD_ERROR_DETAILS = [
  "missing_file",
  "bad_owner",
  "too_long",
  "syntax",
  "duplicate",
  "bad_value",
  "forbidden_dataset",
  "too_many",
  "unknown_key",
  "allow_contains_twinraid",
  "base_unusable",
  "private_unusable",
  "state_unusable",
  "in_unusable",
  "in_unexpected_content",
  "mount_failed",
  "in_wrong_mount",
  "request_create_failed",
  "request_is_directory",
  "request_is_symlink",
  "request_not_regular",
  "request_bad_owner",
  "request_hardlink",
] as const;
export type GuardErrorDetail = (typeof GUARD_ERROR_DETAILS)[number];

export const GUARD_CONTAINER_STATES = ["running", "stopped", "missing", "self", "unknown"] as const;
export type GuardContainerState = (typeof GUARD_CONTAINER_STATES)[number];

export const GUARD_RUN_ENDS = [
  "finish",
  "deadman_heartbeat",
  "deadman_max",
  "stop_command",
] as const;
export type GuardRunEnd = (typeof GUARD_RUN_ENDS)[number];

export const GUARD_RESTARTS = [
  "started",
  "already_running",
  "changed",
  "gone",
  "start_failed",
] as const;
export type GuardRestart = (typeof GUARD_RESTARTS)[number];

export const GUARD_SELF_DATASETS = [
  "found",
  "missing",
  "outside",
  "no_container",
  "unknown",
] as const;
export type GuardSelfDataset = (typeof GUARD_SELF_DATASETS)[number];

export interface GuardContainer {
  name: string;
  state: GuardContainerState;
}

export interface GuardRun {
  opened_at: string;
  heartbeat_deadline: string;
  max_deadline: string;
  stopped: string[];
}

export interface GuardLastRun {
  opened_at: string;
  closed_at: string;
  reason: GuardRunEnd;
  containers: { name: string; result: GuardRestart }[];
}

export interface GuardDataset {
  name: string;
  // null: unbekannt, weil ZFS nicht verfügbar ist.
  present: boolean | null;
  referenced: number | null;
  compression: string | null;
  // Ab v0.5.1: eigene Snapshots, Basis und Lesezeichen (Konzept 3.6).
  snapshots: number | null;
  oldest_snapshot_at: string | null;
  // Neuester eigener Snapshot (ab Protokoll 4 vom Wächter, sonst aus dem Job; v0.5.5).
  newest_snapshot_at: string | null;
  base_created_at: string | null;
  bookmark: boolean | null;
  // Ab v0.5.2: Die gehaltene Basis fehlt oder ist veraltet (Hinweis source_base_hold_missing).
  base_hold_missing: boolean;
}

export interface GuardZfs {
  state: "ok" | "unavailable";
  pool_used: number | null;
  pool_available: number | null;
  datasets: GuardDataset[];
  self_dataset: GuardSelfDataset;
}

export interface GuardLimits {
  max_stop_minutes: number;
  heartbeat_timeout_seconds: number;
  stop_timeout_seconds: number;
  min_run_interval_minutes: number;
  min_snapshot_interval_minutes: number;
  max_deletions: number;
  snapshot_keep_days: number;
  snapshot_reserve_percent: number;
}

// Job, Prüfen und Senden, ab v0.5.1 (Konzept 3.6 und 3.7).
export const GUARD_ORDER_RESULTS = [
  "not_supported",
  "config_invalid",
  "misconfigured",
  "request_not_a_file",
  "docker_unavailable",
  "opened",
  "run_open",
  "too_soon",
  "extended",
  "no_run",
  "finished",
  "stopped",
  "not_running",
  "not_allowed",
  "denied_self",
  "not_found",
  "stop_failed",
  // Ab Version 5 des Wächters: Pause nach einem verworfenen Snapshot.
  "too_soon_probe",
  "job_open",
  "created",
  "zfs_unavailable",
  "no_datasets",
  "dataset_missing",
  "snapshot_low_space",
  "snapshot_limit",
  "snapshot_failed",
  "preparing",
  "no_job",
  "wrong_state",
  "confirmed",
  "not_needed",
  "sending",
  "not_ready",
  "closed",
  // Ab Version 6 (v0.6.1): Auftrag notify.
  "notified",
  "notify_off",
  "notify_invalid",
  "notify_limited",
  "notify_failed",
] as const;
export type GuardOrderResult = (typeof GUARD_ORDER_RESULTS)[number];

export const GUARD_CHECK_RESULTS = [
  "ok",
  "target_not_configured",
  "key_missing",
  "host_untrusted",
  "host_key_mismatch",
  "auth_failed",
  "unreachable",
  "denied",
  "ssh_failed",
  "bad_answer",
] as const;
export type GuardCheckResult = (typeof GUARD_CHECK_RESULTS)[number];

export const GUARD_BLOCKERS = [
  "target_unreachable",
  "mirror_root_missing",
  "mirror_conf_invalid",
  "delegation_mismatch",
  "receive_busy",
  "clone_active",
  "space_low",
  "base_missing",
  "target_exists",
  "not_in_mirror_conf",
  "self_dataset_missing",
  "props_mismatch",
] as const;
export type GuardBlocker = (typeof GUARD_BLOCKERS)[number];

export const GUARD_CONFIRM_REASONS = ["deletions", "shrunk", "no_diff"] as const;
export type GuardConfirmReason = (typeof GUARD_CONFIRM_REASONS)[number];

export const GUARD_DATASET_PROBLEMS = [
  "base_missing",
  "not_in_mirror_conf",
  "target_exists",
  "self_dataset_missing",
] as const;
export type GuardDatasetProblem = (typeof GUARD_DATASET_PROBLEMS)[number];

export type MirrorState = "absent" | "mirror" | "foreign";

// Grund eines gescheiterten Jobs (job.reason, Konzept 3.6): von guard.sh, von ssh oder auf Klein.
export const GUARD_JOB_REASONS = [
  "name_denied",
  "receive_busy",
  "mirror_root_missing",
  "receiver_id_in_use",
  "target_exists",
  "delegation_mismatch",
  "props_mismatch",
  "props_not_applied",
  "clone_active",
  "space_low",
  "too_soon",
  "received_properties",
  "mount_mismatch",
  "refused_other",
  "key_missing",
  "host_untrusted",
  "host_key_mismatch",
  "auth_failed",
  "unreachable",
  "denied",
  "ssh_failed",
  "base_missing",
  "not_ready",
  "self_dataset_missing",
  "send_error",
] as const;
export type GuardJobReason = (typeof GUARD_JOB_REASONS)[number];

// Ergebnis je Share nach dem Senden (datasets[].result).
export const GUARD_DATASET_RESULTS = [
  "ok",
  "skipped",
  "base_missing",
  "not_ready",
  "send_failed",
  "target_refused",
  "target_modified",
] as const;
export type GuardDatasetResult = (typeof GUARD_DATASET_RESULTS)[number];

// Ergebnis von guard.sh sync check (Konzept 3.7); Zahlen in Byte, Zeiten als ISO-Text.
export interface GuardCheckSummary {
  root: "ok" | "missing";
  conf: "ok" | "missing" | "invalid";
  deleg: "ok" | "mismatch" | "id_in_use";
  receive: "idle" | "busy";
  clones: number | null;
  available: number | null;
  size: number | null;
  reserve_percent: number | null;
  keep_days: number | null;
  min_interval_minutes: number | null;
}

export interface GuardCheckMirror {
  name: string;
  state: MirrorState;
  props: "ok" | "mismatch" | null;
  count: number | null;
  newest_created: string | null;
  newest_received: string | null;
  oldest_created: string | null;
}

export interface GuardCheck {
  at: string;
  result: GuardCheckResult;
  summary: GuardCheckSummary | null;
  mirrors: GuardCheckMirror[];
}

// Inhalt eines frischen Status (Herzschlag höchstens 30 s alt).
export interface GuardDetails {
  version: number;
  // Ab v0.5.5: Protokoll 3 oder 4 (Konzept 3.6).
  protocol: number;
  // Ab Protokoll 5: Schalter „notify“ in source-guard.conf; null bei Wächter Version 5.
  notify: boolean | null;
  started_at: string;
  allowed: GuardContainer[];
  run: GuardRun | null;
  last_run: GuardLastRun | null;
  // Frühester nächster Lauf (Pause zwischen zwei Läufen).
  run_allowed_at: string | null;
  zfs: GuardZfs;
  limits: GuardLimits;
  target_configured: boolean;
  target_port: number;
  rejected_count: number;
  // Ab v0.5.1: Key „sync“ und bestätigter Hostkey von Groß auf Klein, letztes check.
  target_key: boolean;
  target_known_host: boolean;
  target_check: GuardCheck | null;
}

export interface SourceGuardStatus {
  state: GuardState;
  setup_problem: GuardSetupProblem | null;
  status_problem: GuardStatusProblem | null;
  error: GuardError | null;
  error_detail: GuardErrorDetail | null;
  config_line: number | null;
  heartbeat_at: string | null;
  heartbeat_age_seconds: number | null;
  details: GuardDetails | null;
  // Ab v0.5.5: Ein stop ist offen; der Wächter gilt so lange länger als aktiv (Konzept 3.6).
  stopping: boolean;
}

export interface ResourceInfo {
  state: ResourceState;
  reason: StatusReason | null;
}

// Nächster Versuch der Statusverbindung, ab v0.4.4 (Konzept 3.5).
export interface WatchRetry {
  at: string;
  // Pause nach einem dauerhaften Fehler; trust-host-key beendet sie sofort.
  paused: boolean;
}

// Aktionen (Konzept 4.2); Spiegel von backend/src/twinraid/shared/actions.py.
export const ACTION_NAMES = [
  "wake_target",
  "shutdown_target",
  "shutdown_target_force_vm",
  "vm_start",
  "vm_stop",
  "vm_force_stop",
  // Probelauf ab v0.5.1, Sync ab v0.5.2 (Konzept 4.3).
  "sync_dry_run",
  "sync_start",
  // Ab v0.6.0: „Groß anlassen“ (Konzept 4.2).
  "auto_shutdown_cancel",
] as const;
export type ActionName = (typeof ACTION_NAMES)[number];

export const ACTION_BLOCKERS = [
  "not_enabled",
  "busy",
  "sync_running",
  "target_online",
  "target_offline",
  "target_unknown",
  "vm_running",
  "vm_off",
  "vm_unknown",
  "force_not_yet",
  "not_offered",
  "other_vms_running",
  "tour",
  // Ab v0.5.1, nur für Probelauf und Sync (Konzept 4.2).
  "source_guard_inactive",
  "levels_mismatch",
  "self_dataset_missing",
  // Ab v0.5.2, nur für den Sync.
  "source_guard_too_soon",
  "target_clone_active",
  "source_guard_snapshot_too_soon",
  // Ab v0.5.5: Pause von 10 s nach einem verworfenen Snapshot (Konzept 3.6).
  "source_guard_probe_too_soon",
] as const;
export type ActionBlocker = (typeof ACTION_BLOCKERS)[number];

export const ACTION_STEPS = [
  "waking",
  "waiting_for_vm_service",
  "starting_vm",
  "stopping_vm",
  "forcing_vm",
  "shutting_down",
] as const;
export type ActionStep = (typeof ACTION_STEPS)[number];

export const ACTION_OUTCOMES = [
  "success",
  "wol_failed",
  "boot_timeout",
  "vm_not_found",
  "vm_not_configured",
  "vm_service_unavailable",
  "vm_start_timeout",
  "vm_stop_timeout",
  "ssh_key_missing",
  "ssh_host_untrusted",
  "ssh_host_key_mismatch",
  "ssh_auth_failed",
  "ssh_unreachable",
  "ssh_denied",
  "ssh_failed",
  "guard_outdated",
  "watch_interrupted",
  "remote_failed",
  "shutdown_timeout",
  "vm_running",
  "other_vms_running",
  "vm_memory_low",
  "vm_device_busy",
  "vm_start_failed",
  "sync_running",
  // Probelauf, ab v0.5.1 (Konzept 4.3 und 5.3).
  "dry_run_success",
  "cancelled",
  "source_guard_inactive",
  "source_guard_lost",
  "source_guard_refused",
  "too_soon",
  // Ab v0.5.5: snapshot in der Pause nach einem verworfenen Snapshot.
  "too_soon_probe",
  "snapshot_low_space",
  "snapshot_limit",
  "prepare_failed",
  "job_timeout",
  "target_check_failed",
  "target_refused",
  "base_missing",
  "self_dataset_missing",
  // Ab v0.5.2: Sync (Konzept 4.3, „Sync in TwinRaid“).
  "deletions_declined",
  "confirmation_timeout",
  "container_restart_failed",
  "send_failed",
  "target_modified",
  // Ab v0.6.0: Zeitplan (Konzept 4.8).
  "schedule_skipped",
  "schedule_missed",
  "confirmation_required",
  "interrupted",
  "internal_error",
] as const;
export type ActionOutcome = (typeof ACTION_OUTCOMES)[number];

export interface RunningAction {
  action: ActionName;
  step: ActionStep;
  started_at: string;
}

// Wer eine Aktion ausgelöst hat (Aktionslog, Konzept 5.3); schedule ab v0.6.0.
export type Trigger = "dashboard" | "automatic" | "schedule";

export interface ActionResult {
  action: ActionName;
  outcome: ActionOutcome;
  finished_at: string;
  // Ab v0.6.0: automatic beim automatischen Herunterfahren (Konzept 4.2).
  trigger: Trigger;
}

export interface ResourceActivity {
  running: RunningAction | null;
  last: ActionResult | null;
}

export interface ActionsSnapshot {
  // null: verfügbar; sonst der Grund, warum nicht.
  availability: Record<ActionName, ActionBlocker | null>;
  target: ResourceActivity;
  vm: ResourceActivity;
  // Gesetzt, sobald ein Herunterfahren der VM läuft oder gescheitert ist.
  force_available_at: string | null;
  // Bis wann „Erzwingen und danach Server herunterfahren“ angeboten wird (Konzept 4.2).
  forced_shutdown_until: string | null;
}

// Grenze des ZFS-Caches auf Groß in Byte (Konzept 3.5, ab v0.5.1); null: nicht lesbar.
export interface TargetZfs {
  arc_max: number | null;
  c_max: number | null;
}

// Probelauf (ab v0.5.1) und Sync (ab v0.5.2, Konzept 4.3); Spiegel von
// backend/src/twinraid/shared/sync.py.
export const SYNC_STEPS = [
  "waking",
  "waiting_for_vm_service",
  "stopping_containers",
  "snapshot",
  "starting_containers",
  "preparing",
  "awaiting_confirm",
  "sending",
  "closing",
] as const;
export type SyncStep = (typeof SYNC_STEPS)[number];

// Grund zu einem Ergebnis: Eintrag aus blockers, Ergebnis von check, eines Auftrags oder
// der Grund aus dem Job (ab v0.5.2).
// Ab v0.6.0 bei schedule_skipped auch die letzte Sperre (Konzept 4.8).
export type SyncReason =
  GuardBlocker | GuardCheckResult | GuardOrderResult | GuardJobReason | ActionBlocker;

export type SyncKind = "dry_run" | "sync";

// Freigabe von Löschungen, auf die der Sync wartet (Konzept 4.3, Schritt 5).
export interface SyncConfirmation {
  reasons: GuardConfirmReason[];
  deletions: number;
  max_deletions: number;
  // Danach schließt der Wächter den Job; null: unbekannt.
  deadline: string | null;
}

// Fortschritt beim Senden (Konzept 4.4); Bytes, Rate in Byte je Sekunde.
export interface SyncProgress {
  share: string | null;
  sent: number;
  total: number;
  // Höchstens 99, bis der Job fertig ist.
  percent: number;
  // Erst wenn Werte über 15 s vorliegen.
  rate: number | null;
  remaining_seconds: number | null;
  finish_at: string | null;
}

export interface SyncRun {
  kind: SyncKind;
  job_id: string;
  step: SyncStep;
  started_at: string;
  // Ab v0.6.0: geplanter Lauf mit seinem Termin (Konzept 4.8).
  trigger: Trigger;
  scheduled_for: string | null;
  // Ab v0.5.2: nach einem Neustart übernommene Übertragung, angehaltene Container,
  // Freigabe, Fortschritt und ein angeforderter Abbruch.
  adopted: boolean;
  containers_stopped: number;
  confirmation: SyncConfirmation | null;
  progress: SyncProgress | null;
  cancelling: boolean;
  // Der Abbruch wartet noch auf die Antwort zu begin, stop oder finish.
  waiting_for_container: boolean;
}

export interface SyncResult {
  kind: SyncKind;
  outcome: ActionOutcome;
  reason: SyncReason | null;
  finished_at: string;
}

export interface SyncMirror {
  state: MirrorState;
  props: "ok" | "mismatch" | null;
  count: number | null;
  newest_received: string | null;
}

export interface SyncShareReport {
  name: string;
  mode: "full" | "incremental" | null;
  base_type: "snapshot" | "bookmark" | null;
  problem: GuardDatasetProblem | null;
  deleted: number | null;
  modified: number | null;
  added: number | null;
  renamed: number | null;
  referenced: number | null;
  base_referenced: number | null;
  size: number | null;
  mirror: SyncMirror | null;
  // Nach dem Senden (ab v0.5.2).
  sent: number | null;
  result: GuardDatasetResult | null;
}

export interface SyncReport {
  kind: SyncKind;
  prepared_at: string;
  snapshot: string;
  awaiting_confirm: boolean;
  confirm_reasons: GuardConfirmReason[];
  send_ready: boolean;
  blockers: GuardBlocker[];
  check: GuardCheck | null;
  shares: SyncShareReport[];
  // Ab v0.5.4: Spiegel je Share aus dem check nach dem Senden (Konzept 4.3).
  mirrors_after_send: boolean;
}

// Die drei Ebenen: twinraid.yaml, source-guard.conf (Klein), mirror.conf (Groß).
export interface SyncLevels {
  configured: string[];
  // null: unbekannt.
  source: string[] | null;
  target: string[] | null;
  target_checked_at: string | null;
}

// Eine Zeile der Sync-Historie (Konzept 5.3, ab v0.5.2).
export interface SyncHistoryShare {
  name: string;
  mode: "full" | "incremental" | null;
  // Ab v0.5.3; ältere Zeilen der Historie haben null.
  base_type: "snapshot" | "bookmark" | null;
  deleted: number | null;
  modified: number | null;
  added: number | null;
  renamed: number | null;
  size: number | null;
  sent: number | null;
  result: GuardDatasetResult | null;
}

export interface SyncHistoryEntry {
  id: string;
  kind: SyncKind;
  trigger: Trigger;
  started_at: string;
  finished_at: string;
  result: ActionOutcome;
  reason: SyncReason | null;
  woke_target: boolean;
  containers_stopped: number;
  adopted: boolean;
  shares: SyncHistoryShare[];
  // Ab v0.6.0: Termin eines geplanten Laufs (UTC); ältere Zeilen haben das Feld nicht.
  scheduled_for?: string | null;
}

export interface SyncStatus {
  running: SyncRun | null;
  last: SyncResult | null;
  report: SyncReport | null;
  levels: SyncLevels;
  // Die letzten 20 Läufe, neueste zuerst (ab v0.5.2).
  history: SyncHistoryEntry[];
  // Ab v0.5.3: Dialog vor dem Sync und frühester nächster Snapshot (Konzept 4.1).
  preview: SyncPreview;
  snapshot_allowed_at: string | null;
  // Ab v0.5.5: Ende der Pause nach einem verworfenen Snapshot, sekundengenau.
  probe_allowed_at: string | null;
}

// Container, die der Sync voraussichtlich anhält (null bei stop_containers: false), und ob
// Groß geweckt würde.
export interface SyncPreview {
  containers: string[] | null;
  wake: boolean;
}

export interface StatusSnapshot {
  source: ResourceInfo;
  target: ResourceInfo;
  vm: ResourceInfo;
  checked_at: string | null;
  job_running: boolean;
  password_set: boolean;
  actions: ActionsSnapshot;
  // Weitere laufende VMs auf Groß (bereinigte Namen); null: unbekannt (Konzept 4.2).
  other_vms_running: string[] | null;
  // Hinweise zu den Kacheln (ab v0.4.3).
  notices: StatusNotice[];
  // Der Worker wartet nach einem Fehler der Statusverbindung (ab v0.4.4); sonst null.
  watch_retry: WatchRetry | null;
  // Wächter auf Klein (ab v0.5.0).
  source_guard: SourceGuardStatus;
  // Grenze des ZFS-Caches auf Groß aus vm-watch (ab v0.5.1); null ohne Statuszeile.
  target_zfs: TargetZfs | null;
  // Probelauf, letztes Ergebnis, Bericht und die drei Ebenen (ab v0.5.1).
  sync: SyncStatus;
  // Ab v0.6.0: Zeitplan (Konzept 4.8) und vorgemerktes Herunterfahren (Konzept 4.2).
  schedule: ScheduleStatus;
  auto_shutdown: AutoShutdownStatus | null;
}

// Zeitplan und automatisches Herunterfahren (ab v0.6.0); Spiegel von
// backend/src/twinraid/shared/schedule.py.
export type Weekday = "mon" | "tue" | "wed" | "thu" | "fri" | "sat" | "sun";

export const SCHEDULE_LIMITS = [
  "min_run_interval_minutes",
  "min_snapshot_interval_minutes",
  "min_interval_minutes",
] as const;
export type ScheduleLimit = (typeof SCHEDULE_LIMITS)[number];

export interface ScheduleWaiting {
  term: string;
  reason: ActionBlocker;
  next_attempt_at: string;
  until: string;
}

export interface ScheduleLast {
  scheduled_for: string;
  outcome: ActionOutcome;
  reason: SyncReason | null;
  finished_at: string;
}

export interface ScheduleStatus {
  enabled: boolean;
  // Im Modus real braucht der Zeitplan actions.sync.
  permitted: boolean;
  timezone: string;
  days: Weekday[];
  time: string;
  wake: boolean;
  shutdown: boolean;
  shutdown_delay_minutes: number;
  play_shutdown: boolean;
  play_delay_minutes: number;
  // Die nächsten drei Termine (UTC); leer, wenn der Zeitplan aus ist.
  next_terms: string[];
  waiting: ScheduleWaiting | null;
  last: ScheduleLast | null;
  shortest_gap_minutes: number | null;
  conflicts: { limit: ScheduleLimit; minutes: number }[];
}

export const AUTO_SHUTDOWN_KINDS = ["after_sync", "after_play"] as const;
export type AutoShutdownKind = (typeof AUTO_SHUTDOWN_KINDS)[number];

export const AUTO_SHUTDOWN_REASONS = [
  "vm_running",
  "vm_unknown",
  "other_vms_running",
  "busy",
  "sync_running",
  "not_enabled",
] as const;
export type AutoShutdownReason = (typeof AUTO_SHUTDOWN_REASONS)[number];

export interface AutoShutdownStatus {
  kinds: AutoShutdownKind[];
  // Zeitpunkt des Herunterfahrens, solange alle Bedingungen gelten; sonst der Grund.
  at: string | null;
  reason: AutoShutdownReason | null;
}

export interface AppInfo {
  version: string;
  mode: RunMode;
  default_language: "de" | "en";
  names: {
    source: string;
    target: string;
    vm: string;
  };
  read_only: boolean;
  // Freigeschaltete Aktionen; im Simulationsmodus alle.
  actions: { wake: boolean; vm: boolean; shutdown: boolean; sync_dry_run: boolean; sync: boolean };
  vm_shutdown_timeout_minutes: number;
}

export interface AuthState {
  authenticated: boolean;
  mode: RunMode;
  password_set: boolean | null;
}

export interface SessionInfo {
  csrf_token: string;
  expires_at: string;
  idle_timeout_seconds: number;
}

export const AUDIT_ACTIONS = [
  "login",
  "logout",
  "session",
  "csrf_check",
  "origin_check",
  "cli_set_password",
  "cli_renew_cert",
  "cli_unlock",
  // Nur bis v0.4.2 (API-Key von Groß); alte Einträge bleiben lesbar.
  "cli_set_api_key",
  "cli_trust_api_cert",
  "ca_change_notice",
  "cli_init_ssh_keys",
  "cli_trust_host_key",
  ...ACTION_NAMES,
  // Ab v0.5.1 (Konzept 5.3).
  "sync_cancel",
  "sync_confirm_deletions",
  "cli_sync_check",
] as const;
export type AuditAction = (typeof AUDIT_ACTIONS)[number];

export const AUDIT_RESULTS = [
  "success",
  "invalid_password",
  "password_not_set",
  "locked",
  "lockout_started",
  "busy",
  "expired",
  "rejected",
  "acknowledged",
  "requested",
] as const;
export type AuditResult = (typeof AUDIT_RESULTS)[number];

export interface AuditEntry {
  at: string;
  client_ip: string | null;
  action: string;
  result: string;
}

export interface CertificateDetails {
  fingerprint_sha256: string;
  not_after: string;
  days_left: number;
  expires_soon: boolean;
}

export interface CaDetails extends CertificateDetails {
  name: string;
  fingerprint_sha1: string;
}

export interface TlsAddressInfo {
  ip_addresses: string[];
  hostnames: string[];
  origin: "detected" | "configured";
  interface: string | null;
}

export const CA_CHANGE_REASONS = [
  "addresses_changed",
  "expired",
  "requested",
  "unusable",
  "legacy_replaced",
] as const;
export type CaChangeReason = (typeof CA_CHANGE_REASONS)[number];

export interface CaChangeInfo {
  changed_at: string;
  reason: CaChangeReason;
}

export interface TlsInfo {
  source: "ca" | "custom";
  server: CertificateDetails;
  ca: CaDetails | null;
  renewal_failed: boolean;
  addresses: TlsAddressInfo;
  // Gesetzt, bis der Hinweis zum CA-Wechsel bestätigt ist.
  ca_change: CaChangeInfo | null;
}

export const LOGIN_ERRORS = [
  "invalid_password",
  "password_not_set",
  "locked",
  "busy",
  "worker_unavailable",
  "invalid_request",
] as const;
export type LoginErrorCode = (typeof LOGIN_ERRORS)[number] | "network";
