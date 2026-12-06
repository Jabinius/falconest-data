export type Status = "PASS" | "WARN" | "FAIL" | "NOT_AVAILABLE" | "RUNNING";

export type View = "run" | "tools" | "evaluation" | "system";

export type Job = {
  id: string;
  file_name?: string;
  status: string;
  progress_stage?: string;
  progress_percent?: number;
  framework?: string;
  framework_version?: string;
  mode?: string;
  created_at?: string;
  finished_at?: string;
  error?: string;
  error_message?: string;
};

export type ToolSummary = {
  id: string;
  name: string;
  version?: string;
  kind: string;
  status: string;
  mode?: string;
  local: boolean;
  doctor: Status;
  recommended: boolean;
  strategy: string;
  model: string;
  model_revision?: string;
  runtime: string;
  device: string;
  best_for: string;
  limitations: string;
  inputs: string[];
  outputs: string[];
};

export type EvaluationResult = {
  id: string;
  lineage: "public_tool" | "local_pipeline";
  candidate: string;
  framework?: string;
  version?: string;
  split: string;
  page_count: number;
  ground_truth_path?: string;
  ground_truth_sha256?: string;
  evaluator_digest?: string;
  evaluator_config_sha256?: string;
  metrics: {
    text_edit_dist?: number;
    formula_cdm?: number;
    table_teds?: number;
    reading_order_edit_dist?: number;
    overall?: number;
  };
  prediction_complete: boolean;
  network?: string;
  report_path?: string;
  formal_comparison_allowed: boolean;
};

export type ConsoleSummary = {
  schema_version: "console-summary-v1";
  generated_at: string;
  run: {
    mode: string;
    counts: { jobs: number; running: number; queued: number; failed: number };
    success_rate: number;
    runner_alive: boolean;
    recent_jobs: Job[];
  };
  tools: {
    production_count: number;
    candidate_count: number;
    ready_count: number;
    experimental_count: number;
    items: ToolSummary[];
  };
  evaluation: {
    status: Status;
    official_sets: Array<{
      id: string;
      split: string;
      page_count: number;
      annotation_path: string;
      annotation_sha256?: string;
      official_ground_truth: boolean;
      formal_comparison_allowed: boolean;
      official_leaderboard_claim_allowed: boolean;
    }>;
    results: EvaluationResult[];
    gates: Array<{ id: string; status: Status }>;
    textbook_reference: {
      id: string;
      status: string;
      formal_comparison_allowed: false;
      ground_truth_path: string;
      reason: string;
    };
  };
  system: {
    workers: Array<{
      worker_id: string;
      status?: string;
      online: boolean;
      current_job_id?: string;
      worker_version?: string;
    }>;
    connections: { mysql: boolean; oss: boolean };
    gpu: { available: boolean; name?: string; memory_free_mib?: number; utilization_percent?: number };
    disk: { total_bytes: number; used_bytes: number; free_bytes: number };
    api: { status: Status; mode: string; protocol: string };
    upgrade: { available: boolean; automatic_promotion: boolean; report_path: string };
  };
  documents: Array<{ id: string; title: string; url: string }>;
};

export type Profile = {
  profile_id: string;
  framework: string;
  framework_version: string;
  mode: string;
  availability?: string;
  recommended?: boolean;
};

export type Artifact = {
  name: string;
  path: string;
  kind?: string;
  mime_type?: string;
  size_bytes?: number;
  content_url?: string;
  viewer_url?: string;
};
