PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS conversations (
    conversation_id TEXT PRIMARY KEY,
    account_id TEXT,
    client_id INTEGER,
    conversation_type TEXT NOT NULL,
    display_name TEXT,
    raw_conversation_id TEXT,
    entry_title TEXT,
    entry_customer_name TEXT,
    entry_source TEXT,
    entry_updated_at INTEGER,
    group_member_count INTEGER,
    is_external_group INTEGER,
    last_message TEXT,
    last_message_at INTEGER,
    status TEXT NOT NULL DEFAULT 'active',
    superseded_by TEXT,
    ended_at INTEGER,
    auto_reply_enabled INTEGER NOT NULL DEFAULT 1,
    paused_until INTEGER,
    tags TEXT,
    remark TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS conversation_scene_assignments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id TEXT NOT NULL,
    binding_id TEXT NOT NULL,
    client_id INTEGER,
    conversation_id TEXT NOT NULL,
    conversation_type TEXT NOT NULL DEFAULT 'private',
    predicted_stage_code TEXT NOT NULL,
    predicted_stage_name TEXT NOT NULL,
    predicted_scene_code TEXT NOT NULL,
    predicted_scene_name TEXT NOT NULL,
    predicted_secondary_scenes TEXT NOT NULL DEFAULT '[]',
    predicted_confidence REAL NOT NULL DEFAULT 0,
    predicted_source TEXT NOT NULL DEFAULT 'ai',
    effective_stage_code TEXT NOT NULL,
    effective_stage_name TEXT NOT NULL,
    effective_scene_code TEXT NOT NULL,
    effective_scene_name TEXT NOT NULL,
    effective_source TEXT NOT NULL DEFAULT 'ai',
    status TEXT NOT NULL DEFAULT 'provisional',
    summary TEXT,
    classification_reason TEXT,
    evidence_message_ids TEXT NOT NULL DEFAULT '[]',
    needs_handoff INTEGER NOT NULL DEFAULT 0,
    knowledge_gap INTEGER NOT NULL DEFAULT 0,
    risk_level TEXT NOT NULL DEFAULT 'low',
    auto_reply_count INTEGER NOT NULL DEFAULT 0,
    human_reply_count INTEGER NOT NULL DEFAULT 0,
    taxonomy_version TEXT NOT NULL,
    graph_version TEXT,
    model_version TEXT,
    prompt_version TEXT,
    operator_id TEXT,
    correction_reason TEXT,
    classified_at INTEGER NOT NULL,
    finalized_at INTEGER,
    reviewed_at INTEGER,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    UNIQUE (account_id, binding_id, conversation_id),
    FOREIGN KEY (conversation_id) REFERENCES conversations (conversation_id)
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id TEXT UNIQUE,
    local_id TEXT,
    server_id TEXT,
    conversation_id TEXT NOT NULL,
    account_id TEXT,
    client_id INTEGER,
    conversation_type TEXT NOT NULL,
    sender_id TEXT,
    sender_name TEXT,
    receiver_id TEXT,
    content TEXT,
    hidden_context TEXT,
    image_description TEXT,
    image_summary TEXT,
    image_description_type INTEGER CHECK (image_description_type IN (1, 2, 3)),
    image_recognition_status TEXT,
    image_recognition_error TEXT,
    content_type INTEGER,
    message_type TEXT,
    event_type INTEGER,
    direction TEXT NOT NULL DEFAULT 'in',
    send_time INTEGER,
    received_at INTEGER NOT NULL,
    raw_json TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    FOREIGN KEY (conversation_id) REFERENCES conversations (conversation_id)
);

CREATE TABLE IF NOT EXISTS reply_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL,
    account_id TEXT,
    client_id INTEGER,
    source_message_ids TEXT,
    outbound_message_id TEXT,
    rule TEXT,
    reply_content TEXT,
    status TEXT NOT NULL,
    delay_seconds REAL,
    result TEXT,
    error TEXT,
    trace_id TEXT,
    ai_provider TEXT,
    final_action TEXT,
    skill_id TEXT,
    skill_version TEXT,
    graph_version TEXT,
    model_version TEXT,
    retrieval_version TEXT,
    task_json TEXT,
    handoff_key TEXT,
    scheduled_at INTEGER,
    sent_at INTEGER,
    created_at INTEGER NOT NULL,
    FOREIGN KEY (conversation_id) REFERENCES conversations (conversation_id)
);

CREATE TABLE IF NOT EXISTS personal_callback_handoffs (
    event_key TEXT PRIMARY KEY,
    account_id TEXT NOT NULL,
    binding_id TEXT NOT NULL,
    receipt TEXT NOT NULL UNIQUE,
    raw_json TEXT NOT NULL,
    status TEXT NOT NULL,
    reason TEXT,
    message_id TEXT,
    reply_record_id INTEGER,
    created_at INTEGER NOT NULL,
    prior_pause REAL,
    takeover_until REAL,
    paired_event_key TEXT
);

CREATE TABLE IF NOT EXISTS reply_review_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    reply_record_id INTEGER,
    conversation_id TEXT NOT NULL,
    source_message_ids TEXT,
    action TEXT NOT NULL,
    operator_id TEXT,
    draft_reply_content TEXT,
    final_reply_content TEXT,
    edited INTEGER NOT NULL DEFAULT 0,
    reason TEXT,
    reason_tags TEXT,
    result TEXT,
    error TEXT,
    created_at INTEGER NOT NULL,
    FOREIGN KEY (reply_record_id) REFERENCES reply_records (id),
    FOREIGN KEY (conversation_id) REFERENCES conversations (conversation_id)
);

CREATE TABLE IF NOT EXISTS reply_chain_annotations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    reply_record_id INTEGER NOT NULL UNIQUE,
    conversation_id TEXT NOT NULL,
    trace_id TEXT,
    predicted_intent TEXT,
    predicted_knowledge_coverage TEXT,
    predicted_answer_level TEXT,
    intent_status TEXT NOT NULL DEFAULT 'pending',
    corrected_intent TEXT,
    knowledge_status TEXT NOT NULL DEFAULT 'pending',
    answer_status TEXT NOT NULL DEFAULT 'pending',
    note TEXT,
    runtime_gap_id TEXT,
    processing_status TEXT NOT NULL DEFAULT 'pending_analysis',
    processing_updated_at INTEGER,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    FOREIGN KEY (reply_record_id) REFERENCES reply_records (id),
    FOREIGN KEY (conversation_id) REFERENCES conversations (conversation_id)
);

CREATE TABLE IF NOT EXISTS merchant_needs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL,
    account_id TEXT,
    client_id INTEGER,
    sender_id TEXT,
    sender_name TEXT,
    need_type TEXT,
    summary TEXT,
    urgency TEXT NOT NULL DEFAULT 'normal',
    status TEXT NOT NULL DEFAULT 'new',
    source_message_ids TEXT,
    last_message_at INTEGER,
    last_reply_at INTEGER,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    FOREIGN KEY (conversation_id) REFERENCES conversations (conversation_id)
);

CREATE TABLE IF NOT EXISTS media_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id TEXT,
    conversation_id TEXT NOT NULL,
    account_id TEXT,
    client_id INTEGER,
    media_type TEXT,
    file_name TEXT,
    file_path TEXT,
    file_size INTEGER,
    width INTEGER,
    height INTEGER,
    md5 TEXT,
    sha256 TEXT,
    file_id TEXT,
    aes_key TEXT,
    cdn_type INTEGER,
    download_status TEXT NOT NULL DEFAULT 'pending',
    attempt_count INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    source_variant TEXT,
    original_status TEXT,
    original_attempt_count INTEGER NOT NULL DEFAULT 0,
    original_error TEXT,
    original_updated_at INTEGER,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    FOREIGN KEY (conversation_id) REFERENCES conversations (conversation_id)
);

CREATE TABLE IF NOT EXISTS image_recognitions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id TEXT NOT NULL UNIQUE,
    sha256 TEXT NOT NULL,
    status TEXT NOT NULL,
    recognized_text TEXT,
    key_information TEXT,
    image_category TEXT,
    description TEXT,
    model_name TEXT,
    error TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    FOREIGN KEY (message_id) REFERENCES messages (message_id)
);

CREATE TABLE IF NOT EXISTS group_members (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    name TEXT,
    room_nickname TEXT,
    corp_id TEXT,
    acctid TEXT,
    invite_user_id TEXT,
    is_admin INTEGER,
    is_creator INTEGER,
    join_time INTEGER,
    raw_json TEXT,
    updated_at INTEGER NOT NULL,
    UNIQUE (conversation_id, user_id),
    FOREIGN KEY (conversation_id) REFERENCES conversations (conversation_id)
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at INTEGER NOT NULL
);

-- Proactive actions store only redacted/hashing-safe audit data.  Search
-- tickets and other transient credentials remain in process memory only.
CREATE TABLE IF NOT EXISTS proactive_actions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id TEXT NOT NULL UNIQUE,
    action_type TEXT NOT NULL,
    client_id INTEGER NOT NULL,
    target_key TEXT,
    target_label TEXT,
    group_id TEXT,
    group_label TEXT,
    verify_summary TEXT,
    command_type INTEGER,
    dry_run INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    result_summary TEXT,
    error_summary TEXT,
    proactive_batch_id TEXT,
    proactive_candidate_id INTEGER,
    operator_id TEXT,
    rule_hash TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

-- The ciphertext columns only live on the Windows client.  APIs and normal
-- audit logs use the adjacent masks/hashes and never return the ciphertext.
CREATE TABLE IF NOT EXISTS proactive_rule_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rule_id TEXT NOT NULL,
    rule_version INTEGER NOT NULL,
    rule_hash TEXT NOT NULL,
    rule_json TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    UNIQUE (rule_id, rule_version)
);

CREATE TABLE IF NOT EXISTS proactive_pipeline_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_key TEXT NOT NULL UNIQUE,
    trigger_type TEXT NOT NULL,
    status TEXT NOT NULL,
    batch_id TEXT,
    candidate_count INTEGER NOT NULL DEFAULT 0,
    rule_read_at INTEGER,
    error_summary TEXT,
    started_at INTEGER NOT NULL,
    finished_at INTEGER
);

CREATE TABLE IF NOT EXISTS proactive_batches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id TEXT NOT NULL UNIQUE,
    rule_snapshot_id INTEGER NOT NULL,
    rule_hash TEXT NOT NULL,
    status TEXT NOT NULL,
    dry_run INTEGER NOT NULL DEFAULT 1,
    candidate_count INTEGER NOT NULL DEFAULT 0,
    operator_id TEXT,
    verify_message TEXT,
    execution_lease_owner TEXT,
    execution_lease_until INTEGER,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL,
    FOREIGN KEY (rule_snapshot_id) REFERENCES proactive_rule_snapshots (id)
);

CREATE TABLE IF NOT EXISTS proactive_batch_candidates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id TEXT NOT NULL,
    uid_ciphertext TEXT NOT NULL,
    uid_hash TEXT NOT NULL,
    uid_mask TEXT NOT NULL,
    phone_ciphertext TEXT,
    phone_hash TEXT,
    phone_mask TEXT,
    profile_json TEXT NOT NULL DEFAULT '{}',
    selection_reason TEXT,
    selected_remote_candidate_id TEXT,
    selected_candidate_ref TEXT,
    review_candidates_json TEXT NOT NULL DEFAULT '[]',
    exception_type TEXT,
    operator_id TEXT,
    reviewed_at INTEGER,
    retry_count INTEGER NOT NULL DEFAULT 0,
    proactive_action_id INTEGER,
    verify_message TEXT,
    verify_template_id TEXT,
    verify_template_version INTEGER,
    verify_branch TEXT,
    verify_content_hash TEXT,
    request_submitted_at INTEGER,
    confirmed_at INTEGER,
    status TEXT NOT NULL,
    error_summary TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    FOREIGN KEY (batch_id) REFERENCES proactive_batches (batch_id)
);

-- Local lifecycle journal.  This is the execution source of truth for
-- proactive contact work; Feishu only receives a projection of its approved
-- display fields.  Raw remote identifiers are encrypted on the client and
-- their hashes are used for lookups and idempotency.
CREATE TABLE IF NOT EXISTS proactive_contact_retries (
    uid_hash TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL,
    candidate_id INTEGER NOT NULL,
    failure_key TEXT NOT NULL,
    failed_at INTEGER NOT NULL,
    status TEXT NOT NULL,
    retry_day TEXT NOT NULL DEFAULT '',
    retry_count INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS proactive_customers (
    uid TEXT PRIMARY KEY,
    uid_hash TEXT NOT NULL UNIQUE,
    uid_ciphertext TEXT NOT NULL,
    phone_ciphertext TEXT,
    phone_hash TEXT,
    phone_mask TEXT,
    nickname TEXT,
    profile_json TEXT NOT NULL DEFAULT '{}',
    doris_snapshot_json TEXT NOT NULL DEFAULT '{}',
    computed_customer_tags_json TEXT NOT NULL DEFAULT '[]',
    wechat_status TEXT NOT NULL DEFAULT '未添加',
    lifecycle_status TEXT NOT NULL DEFAULT '待加人',
    sop_stage TEXT,
    state_version INTEGER NOT NULL DEFAULT 0,
    last_event_id TEXT,
    dimension_record_id TEXT,
    dimension_target_id TEXT,
    dimension_collected_at INTEGER,
    dimension_sync_status TEXT NOT NULL DEFAULT 'pending',
    source_rule_id TEXT,
    source_rule_version INTEGER,
    source_rule_hash TEXT,
    first_pool_at INTEGER,
    last_hit_at INTEGER,
    batch_id TEXT,
    connected_at INTEGER,
    requested_at INTEGER,
    conversation_id TEXT,
    account_id TEXT,
    client_id INTEGER,
    channel TEXT,
    remote_target_hash TEXT,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    last_attempt_at INTEGER,
    next_attempt_at INTEGER,
    claim_token TEXT,
    claim_client_id TEXT,
    claim_expires_at INTEGER,
    error_type TEXT,
    error_summary TEXT,
    operator_id TEXT,
    proactive_send_status TEXT,
    stage_entered_at INTEGER,
    next_executable_at INTEGER,
    message_sequence INTEGER,
    message_count INTEGER NOT NULL DEFAULT 0,
    last_message_at INTEGER,
    next_message_at INTEGER,
    stop_reason TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS proactive_customer_tag_sources (
    uid TEXT NOT NULL,
    tag TEXT NOT NULL,
    rule_id TEXT NOT NULL,
    rule_version INTEGER,
    source_hash TEXT NOT NULL DEFAULT '',
    updated_at INTEGER NOT NULL,
    PRIMARY KEY (uid, tag, rule_id),
    FOREIGN KEY (uid) REFERENCES proactive_customers (uid)
);

CREATE TABLE IF NOT EXISTS proactive_dimension_quota_resets (
    dimension_target_id TEXT PRIMARY KEY,
    reset_at INTEGER NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS proactive_contact_mappings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    uid TEXT NOT NULL,
    remote_contact_id_ciphertext TEXT,
    remote_contact_id_hash TEXT NOT NULL,
    contact_type TEXT NOT NULL DEFAULT 'wechat',
    account_id TEXT NOT NULL DEFAULT '',
    client_id INTEGER NOT NULL DEFAULT 0,
    mapping_status TEXT NOT NULL DEFAULT 'pending',
    conversation_id TEXT,
    requested_at INTEGER,
    confirmed_at INTEGER,
    last_seen_at INTEGER,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    UNIQUE (client_id, account_id, remote_contact_id_hash),
    UNIQUE (uid, client_id, account_id),
    FOREIGN KEY (uid) REFERENCES proactive_customers (uid)
);

CREATE TABLE IF NOT EXISTS proactive_lifecycle_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL UNIQUE,
    uid TEXT NOT NULL,
    old_wechat_status TEXT,
    new_wechat_status TEXT,
    old_lifecycle_status TEXT,
    new_lifecycle_status TEXT,
    old_sop_stage TEXT,
    new_sop_stage TEXT,
    reason TEXT,
    source TEXT,
    state_version INTEGER NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at INTEGER NOT NULL,
    FOREIGN KEY (uid) REFERENCES proactive_customers (uid)
);

CREATE TABLE IF NOT EXISTS proactive_state_outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL,
    uid TEXT NOT NULL,
    destination TEXT NOT NULL DEFAULT 'dimension',
    payload_json TEXT NOT NULL DEFAULT '{}',
    state_version INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending',
    owner TEXT,
    lease_until INTEGER,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    next_attempt_at INTEGER,
    last_error TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    UNIQUE (event_id, destination),
    FOREIGN KEY (uid) REFERENCES proactive_customers (uid)
);

CREATE TABLE IF NOT EXISTS proactive_lifecycle_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    idempotency_key TEXT NOT NULL UNIQUE,
    uid TEXT NOT NULL,
    rule_id TEXT NOT NULL,
    rule_version INTEGER NOT NULL,
    message_sequence INTEGER NOT NULL,
    content TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    due_at INTEGER NOT NULL,
    state_version INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    owner TEXT,
    lease_until INTEGER,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    next_attempt_at INTEGER,
    error_summary TEXT,
    sent_at INTEGER,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    FOREIGN KEY (uid) REFERENCES proactive_customers (uid)
);

CREATE INDEX IF NOT EXISTS idx_messages_conversation_time
    ON messages (conversation_id, received_at);

CREATE INDEX IF NOT EXISTS idx_scene_scope_time
    ON conversation_scene_assignments (account_id, binding_id, updated_at);

CREATE INDEX IF NOT EXISTS idx_scene_effective
    ON conversation_scene_assignments (account_id, binding_id, effective_scene_code, status);

CREATE INDEX IF NOT EXISTS idx_scene_review
    ON conversation_scene_assignments (account_id, binding_id, status, predicted_confidence);

CREATE TRIGGER IF NOT EXISTS trg_finalize_conversation_scene
AFTER UPDATE OF status ON conversations
WHEN NEW.status = 'closed' AND OLD.status <> 'closed'
BEGIN
    UPDATE conversation_scene_assignments
       SET status = CASE
               WHEN effective_source = 'manual' THEN 'reviewed'
               WHEN status = 'needs_review' THEN 'needs_review'
               ELSE 'final'
           END,
           finalized_at = COALESCE(finalized_at, NEW.ended_at, NEW.updated_at),
           updated_at = MAX(updated_at, NEW.updated_at)
     WHERE conversation_id = NEW.conversation_id
       AND account_id = COALESCE(NULLIF(NEW.account_id, ''), account_id);
END;

CREATE INDEX IF NOT EXISTS idx_messages_sender_time
    ON messages (sender_id, received_at);

CREATE INDEX IF NOT EXISTS idx_messages_send_time
    ON messages (send_time);

CREATE INDEX IF NOT EXISTS idx_reply_records_conversation_time
    ON reply_records (conversation_id, created_at);

CREATE INDEX IF NOT EXISTS idx_reply_records_outbound_message
    ON reply_records (outbound_message_id);

CREATE INDEX IF NOT EXISTS idx_reply_review_events_conversation_time
    ON reply_review_events (conversation_id, created_at);

CREATE INDEX IF NOT EXISTS idx_reply_review_events_record
    ON reply_review_events (reply_record_id, action, created_at);

CREATE INDEX IF NOT EXISTS idx_reply_chain_annotations_conversation
    ON reply_chain_annotations (conversation_id, updated_at);

CREATE INDEX IF NOT EXISTS idx_reply_chain_annotations_status
    ON reply_chain_annotations (intent_status, knowledge_status, answer_status, updated_at);

CREATE INDEX IF NOT EXISTS idx_merchant_needs_status
    ON merchant_needs (status, updated_at);

CREATE INDEX IF NOT EXISTS idx_media_files_message
    ON media_files (message_id);

CREATE INDEX IF NOT EXISTS idx_image_recognitions_sha256
    ON image_recognitions (sha256, status);

CREATE INDEX IF NOT EXISTS idx_group_members_conversation
    ON group_members (conversation_id, updated_at);

CREATE INDEX IF NOT EXISTS idx_proactive_actions_target_time
    ON proactive_actions (action_type, client_id, target_key, created_at);

CREATE INDEX IF NOT EXISTS idx_proactive_actions_group_time
    ON proactive_actions (action_type, client_id, group_id, created_at);

CREATE INDEX IF NOT EXISTS idx_proactive_batches_status_time
    ON proactive_batches (status, created_at);

CREATE INDEX IF NOT EXISTS idx_proactive_candidates_batch_status
    ON proactive_batch_candidates (batch_id, status);

CREATE INDEX IF NOT EXISTS idx_proactive_candidates_uid_hash
    ON proactive_batch_candidates (uid_hash, created_at);

CREATE INDEX IF NOT EXISTS idx_proactive_pipeline_runs_time
    ON proactive_pipeline_runs (started_at, status);

CREATE INDEX IF NOT EXISTS idx_proactive_candidates_review
    ON proactive_batch_candidates (status, exception_type, updated_at);

CREATE INDEX IF NOT EXISTS idx_proactive_customers_status
    ON proactive_customers (wechat_status, lifecycle_status, claim_expires_at);

CREATE INDEX IF NOT EXISTS idx_proactive_customer_tag_sources_uid
    ON proactive_customer_tag_sources (uid, updated_at);

CREATE INDEX IF NOT EXISTS idx_proactive_customers_dimension_target
    ON proactive_customers (dimension_target_id, created_at, updated_at);

CREATE INDEX IF NOT EXISTS idx_proactive_customers_dimension_target_window
    ON proactive_customers (dimension_target_id, dimension_collected_at, updated_at);

CREATE INDEX IF NOT EXISTS idx_proactive_customers_remote_target
    ON proactive_customers (remote_target_hash, client_id, account_id);

CREATE INDEX IF NOT EXISTS idx_proactive_contact_mappings_uid
    ON proactive_contact_mappings (uid, mapping_status, updated_at);

CREATE INDEX IF NOT EXISTS idx_proactive_contact_mappings_conversation
    ON proactive_contact_mappings (conversation_id, mapping_status);

CREATE INDEX IF NOT EXISTS idx_proactive_lifecycle_events_uid_time
    ON proactive_lifecycle_events (uid, created_at);

CREATE INDEX IF NOT EXISTS idx_proactive_state_outbox_claim
    ON proactive_state_outbox (destination, status, next_attempt_at, lease_until, id);

CREATE INDEX IF NOT EXISTS idx_proactive_lifecycle_messages_due
    ON proactive_lifecycle_messages (status, due_at, next_attempt_at, lease_until);

CREATE TABLE IF NOT EXISTS pick_record_dispatches (
    record_id TEXT PRIMARY KEY,
    uid_hash TEXT NOT NULL,
    target_type TEXT NOT NULL DEFAULT 'private',
    target_hash TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    text_sent INTEGER NOT NULL DEFAULT 0,
    sent_attachment_tokens_json TEXT NOT NULL DEFAULT '[]',
    attempt_count INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    sent_at INTEGER
);

CREATE INDEX IF NOT EXISTS idx_pick_record_dispatches_status
    ON pick_record_dispatches (status, updated_at);

CREATE TABLE IF NOT EXISTS ai_evaluation_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    start_at INTEGER NOT NULL,
    end_at INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    model TEXT,
    prompt_version TEXT,
    total_candidates INTEGER NOT NULL DEFAULT 0,
    total_scored INTEGER NOT NULL DEFAULT 0,
    total_failed INTEGER NOT NULL DEFAULT 0,
    summary_json TEXT,
    error TEXT,
    created_at INTEGER NOT NULL,
    started_at INTEGER,
    finished_at INTEGER
);

CREATE TABLE IF NOT EXISTS ai_reply_evaluations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL,
    reply_record_id INTEGER NOT NULL,
    conversation_id TEXT NOT NULL,
    reply_status TEXT NOT NULL,
    source_message_ids TEXT,
    context_json TEXT,
    scores_json TEXT,
    total_score REAL,
    should_reply TEXT,
    handoff_assessment TEXT,
    issues_json TEXT,
    improvement_targets_json TEXT,
    reason TEXT,
    raw_response TEXT,
    error TEXT,
    created_at INTEGER NOT NULL,
    UNIQUE (run_id, reply_record_id),
    FOREIGN KEY (run_id) REFERENCES ai_evaluation_runs (id)
);

CREATE TABLE IF NOT EXISTS ai_improvement_suggestions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL,
    category TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT,
    evidence_reply_record_ids TEXT,
    priority TEXT NOT NULL DEFAULT 'medium',
    status TEXT NOT NULL DEFAULT 'pending',
    created_at INTEGER NOT NULL,
    FOREIGN KEY (run_id) REFERENCES ai_evaluation_runs (id)
);

CREATE TABLE IF NOT EXISTS quality_review_actions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    evaluation_id INTEGER NOT NULL,
    run_id INTEGER NOT NULL,
    reply_record_id INTEGER NOT NULL,
    conversation_id TEXT NOT NULL,
    human_status TEXT NOT NULL DEFAULT 'pending',
    action_type TEXT NOT NULL DEFAULT 'none',
    human_reason TEXT,
    suggested_change TEXT,
    priority TEXT NOT NULL DEFAULT 'medium',
    owner TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    UNIQUE (evaluation_id),
    FOREIGN KEY (evaluation_id) REFERENCES ai_reply_evaluations (id),
    FOREIGN KEY (run_id) REFERENCES ai_evaluation_runs (id)
);

CREATE INDEX IF NOT EXISTS idx_ai_eval_runs_status ON ai_evaluation_runs (status, created_at);
CREATE INDEX IF NOT EXISTS idx_ai_reply_evals_run ON ai_reply_evaluations (run_id);
CREATE INDEX IF NOT EXISTS idx_ai_reply_evals_conv ON ai_reply_evaluations (conversation_id);
CREATE INDEX IF NOT EXISTS idx_ai_suggestions_run ON ai_improvement_suggestions (run_id, category);
CREATE INDEX IF NOT EXISTS idx_quality_reviews_eval ON quality_review_actions (evaluation_id);
CREATE INDEX IF NOT EXISTS idx_quality_reviews_action ON quality_review_actions (action_type, human_status, updated_at);
