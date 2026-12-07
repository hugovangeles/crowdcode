# CrowdCode — Database Schema & ERD

All primary keys use UUIDv4 (`UUID`). Tenant isolation is enforced via `organization_id` and `project_id` foreign keys. Sensitive fields (`api_key_encrypted`, `access_token_encrypted`, `webhook_secret_encrypted`) are encrypted at rest with Fernet (AES-128-CBC + HMAC-SHA256) derived from `CROWDCODE_SECRET_KEY`.

## Entity Relationship Diagram (Mermaid)

```mermaid
erDiagram
    organizations ||--o{ organization_members : has
    users ||--o{ organization_members : joins
    organizations ||--o{ projects : owns
    projects ||--o{ project_members : has
    projects ||--|| project_settings : configures
    projects ||--o{ repositories : connects
    repositories ||--o{ repository_connections : authenticates
    projects ||--|| project_states : maintains
    project_states ||--o{ project_state_versions : versions
    projects ||--o{ intents : receives
    intents ||--o{ intent_versions : tracks
    intents ||--o{ intent_impacts : estimates
    intents ||--o{ intent_dependencies : depends_on
    projects ||--o{ conflicts : detects
    conflicts ||--o{ conflict_intents : links
    intents ||--o{ conflict_intents : participates
    conflicts ||--o{ conflict_analyses : explains
    conflicts ||--o| discussion_rooms : opens
    discussion_rooms ||--o{ discussion_messages : contains
    discussion_rooms ||--o{ discussion_participants : invites
    conflicts ||--o{ resolution_proposals : proposes
    resolution_proposals ||--o{ proposal_options : offers
    resolution_proposals ||--o{ decision_approvals : collects
    resolution_proposals ||--o| decisions : produces
    decisions ||--o{ execution_tasks : schedules
    execution_tasks ||--o{ execution_task_dependencies : requires
    execution_tasks ||--o{ agent_runs : runs
    agent_runs ||--o{ agent_logs : emits
    execution_tasks ||--o{ implementation_plans : plans
    execution_tasks ||--o{ code_changes : modifies
    execution_tasks ||--o{ pull_requests : opens
    execution_tasks ||--o{ validation_runs : validates
    validation_runs ||--o{ validation_results : records
    users ||--o{ notifications : receives
    organizations ||--o{ audit_logs : audits
    projects ||--o{ integration_configs : configures
    projects ||--o{ webhook_events : ingests
```

## Implemented Tables (36 Core Tables)

1. `organizations` (`id`, `name`, `slug`, `billing_tier`, `created_at`, `updated_at`, `deleted_at`)
2. `users` (`id`, `email`, `username`, `full_name`, `password_hash`, `avatar_color`, `is_active`, `created_at`, `updated_at`)
3. `organization_members` (`id`, `organization_id`, `user_id`, `role`, `created_at`)
4. `projects` (`id`, `organization_id`, `name`, `slug`, `description`, `status`, `canonical_branch`, `version`, `created_at`, `updated_at`, `deleted_at`)
5. `project_members` (`id`, `project_id`, `user_id`, `roles` JSON list, `created_at`, `updated_at`)
6. `project_settings` (`id`, `project_id`, `execution_mode`, `queue_scheduling`, `approval_policy` JSON, `auto_analyze`, `require_ai_review_gate`, `updated_at`)
7. `repositories` (`id`, `project_id`, `provider`, `repo_name`, `remote_url`, `local_path`, `default_branch`, `protected_branches` JSON, `is_connected`, `last_synced_at`, `created_at`)
8. `repository_connections` (`id`, `repository_id`, `auth_type`, `access_token_encrypted`, `webhook_secret_encrypted`, `status`, `created_at`, `updated_at`)
9. `project_states` (`id`, `project_id`, `current_version`, `proposed_state` JSON, `approved_target_state` JSON, `implemented_state` JSON, `validated_state` JSON, `updated_at`)
10. `project_state_versions` (`id`, `project_state_id`, `project_id`, `version`, `state_layer`, `snapshot` JSON, `diff_summary`, `change_reason`, `decision_id`, `execution_task_id`, `git_commit_sha`, `created_by_id`, `created_at`)
11. `intents` (`id`, `project_id`, `contributor_id`, `title`, `original_prompt`, `normalized_description`, `intent_category`, `business_goal`, `desired_behavior`, `affected_modules` JSON, `affected_entities` JSON, `affected_apis` JSON, `data_requirements` JSON, `performance_constraints` JSON, `security_constraints` JSON, `dependencies` JSON, `acceptance_criteria` JSON, `priority`, `deadline`, `attachments` JSON, `discussion_context`, `status`, `version`, `created_at`, `updated_at`, `deleted_at`)
12. `intent_versions` (`id`, `intent_id`, `version`, `prompt_snapshot`, `structured_snapshot` JSON, `change_note`, `edited_by_id`, `created_at`)
13. `intent_dependencies` (`id`, `intent_id`, `depends_on_intent_id`, `dependency_type`, `created_at`)
14. `intent_impacts` (`id`, `intent_id`, `affected_features` JSON, `affected_modules` JSON, `potential_files` JSON, `related_apis` JSON, `database_impact`, `security_impact`, `performance_impact`, `risk_level`, `complexity`, `confidence_score`, `missing_information` JSON, `recommended_next_step`, `created_at`)
15. `conflicts` (`id`, `project_id`, `conflict_code`, `title`, `topic`, `conflict_category`, `severity`, `status`, `affected_modules` JSON, `detected_at`, `resolved_at`, `version`)
16. `conflict_intents` (`id`, `conflict_id`, `intent_id`, `role_in_conflict`, `created_at`)
17. `conflict_analyses` (`id`, `conflict_id`, `summary`, `actual_disagreement`, `factual_vs_preference`, `hidden_assumptions` JSON, `potential_consequences`, `recommended_resolution`, `confidence_score`, `evidence` JSON, `provider_used`, `tokens_used`, `created_at`)
18. `discussion_rooms` (`id`, `project_id`, `conflict_id`, `title`, `status`, `ai_summary`, `meeting_recommendation` JSON, `closed_reason`, `closed_by_id`, `created_at`, `closed_at`)
19. `discussion_messages` (`id`, `room_id`, `sender_id`, `sender_type`, `message_type`, `content`, `mentions` JSON, `reactions` JSON, `attachments` JSON, `parent_id`, `created_at`)
20. `discussion_participants` (`id`, `room_id`, `user_id`, `role_label`, `joined_at`, `last_read_at`)
21. `resolution_proposals` (`id`, `project_id`, `conflict_id`, `room_id`, `title`, `problem_summary`, `selected_option_key`, `recommended_option_key`, `reasoning`, `technical_implications`, `business_implications`, `risks` JSON, `acceptance_criteria` JSON, `required_approvals` JSON, `status`, `version`, `created_by_id`, `created_at`, `updated_at`)
22. `proposal_options` (`id`, `proposal_id`, `option_key`, `title`, `description`, `architecture_impact`, `pros` JSON, `cons` JSON, `trade_offs`, `is_recommended`)
23. `decisions` (`id`, `project_id`, `proposal_id`, `decision_code`, `conflict_ids` JSON, `related_intent_ids` JSON, `final_agreed_behavior`, `rejected_alternatives` JSON, `reasons`, `risks_accepted` JSON, `approvers` JSON, `acceptance_criteria` JSON, `project_state_version`, `status`, `version`, `supersedes_decision_id`, `created_at`)
24. `decision_approvals` (`id`, `proposal_id`, `user_id`, `proposal_version`, `decision_choice`, `role_at_approval`, `comment`, `created_at`)
25. `execution_tasks` (`id`, `project_id`, `decision_id`, `source_intent_ids` JSON, `contributor_id`, `priority`, `assigned_agent`, `execution_mode`, `status`, `current_stage`, `progress`, `branch_name`, `worktree_path`, `idempotency_key`, `retry_count`, `max_retries`, `error_details`, `started_at`, `completed_at`, `created_at`, `updated_at`)
26. `execution_task_dependencies` (`id`, `task_id`, `depends_on_task_id`)
27. `agent_runs` (`id`, `task_id`, `agent_role`, `provider`, `model_name`, `status`, `prompt_tokens`, `completion_tokens`, `cost_usd`, `started_at`, `finished_at`, `error_message`)
28. `agent_logs` (`id`, `task_id`, `agent_run_id`, `level`, `stage`, `message`, `metadata_json` JSON, `created_at`)
29. `implementation_plans` (`id`, `task_id`, `summary`, `affected_files` JSON, `steps` JSON, `validation_plan` JSON, `created_at`)
30. `code_changes` (`id`, `task_id`, `file_path`, `change_type`, `diff_text`, `lines_added`, `lines_removed`, `created_at`)
31. `pull_requests` (`id`, `project_id`, `task_id`, `pr_number`, `title`, `description`, `source_branch`, `target_branch`, `status`, `merge_gate_status`, `github_pr_url`, `commit_sha`, `ai_review_summary`, `ai_review_comments` JSON, `human_approved_by` JSON, `merged_at`, `created_at`)
32. `validation_runs` (`id`, `task_id`, `pull_request_id`, `status`, `total_checks`, `passed_checks`, `failed_checks`, `duration_ms`, `started_at`, `finished_at`)
33. `validation_results` (`id`, `validation_run_id`, `check_type`, `check_name`, `status`, `output`, `is_blocking`, `duration_ms`)
34. `notifications` (`id`, `user_id`, `project_id`, `event_type`, `title`, `body`, `resource_type`, `resource_id`, `dedup_key`, `is_read`, `created_at`)
35. `audit_logs` (`id`, `organization_id`, `project_id`, `actor_id`, `action`, `resource_type`, `resource_id`, `details` JSON, `ip_address`, `created_at`)
36. `integration_configs` (`id`, `organization_id`, `project_id`, `provider_type`, `provider_name`, `config_public` JSON, `secret_encrypted`, `is_enabled`, `status`, `updated_at`)
37. `webhook_events` (`id`, `project_id`, `provider`, `delivery_id`, `event_type`, `payload` JSON, `signature_valid`, `processed_at`, `created_at`)
