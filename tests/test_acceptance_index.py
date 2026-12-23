"""Trace the numbered v0.2 acceptance scenarios to collected offline tests."""

import ast
import re
from collections.abc import Iterator
from functools import cache
from pathlib import Path

from kankan import tune


ROOT = Path(__file__).resolve().parents[1]
# Targets are module stems and test names without the test_ prefix.
ACCEPTANCE = {
    "done-prefix": {
        1: ("launcher_delivery:a_card_moved_to_done_by_the_launcher_loses_its_prefix_when_the_task_is_lost",),
        2: ("launcher_delivery:a_card_the_user_moved_from_done_loses_its_prefix_when_the_task_is_lost",),
        3: ("launcher_delivery:a_card_taken_by_another_holder_keeps_its_prefix_when_the_task_is_lost",),
        4: ("dispatcher_cycle:one_cycle_removes_leftover_prefixes_in_done_and_blocked",
            "reconcile:reconcile_reports_and_removes_leftover_prefixes_in_done_and_blocked"),
        5: ("dispatcher_cycle:leftover_cleanup_keeps_the_mark_and_the_users_lists",
            "reconcile:reconcile_reports_and_removes_leftover_prefixes_in_done_and_blocked"),
        6: ("dispatcher_cycle:leftover_cleanup_leaves_a_done_card_held_by_a_live_instance",),
    },
    "doctor-output": {
        1: ("doctor:doctor_shows_a_harness_before_its_login_check_answers",),
        2: ("phase_settings:run_checks_reports_each_type_before_the_next_is_tried",
            "doctor:doctor_reports_the_first_model_before_the_second_is_tried"),
        3: ("doctor:doctor_cli_manual_steps_and_suggestions",),
        4: ("doctor:doctor_cli_plain_success",),
        5: ("doctor:doctor_cli_json_is_one_envelope", "doctor:doctor_board_list_limit_only_during_repair"),
        6: ("doctor:doctor_keeps_the_credentials_finding_when_the_board_stops_answering",),
        7: ("doctor:doctor_cli_keeps_findings_on_fatal_board_error",),
        8: ("doctor:doctor_cli_repairs_after_stdout_reader_closes",),
        9: ("doctor:doctor_shows_the_earlier_findings_before_asking_about_older_caches",),
    },
    "skip-affected-files": {
        1: ("dispatcher_crash:skip_affected_files_check_added_and_ticked_claims_waiting_card",
            "dispatcher_crash:skip_affected_files_check_ticked_in_place_claims_waiting_card",
            "launcher_activation:activation_releases_reservation_when_skip_affected_files_check_unticked"),
        2: ("dispatcher_crash:skip_affected_files_check_respects_dependency_then_waits_after_untick",),
        3: ("overlap:opted_in_card_proceeds_and_still_blocks_later_cards",),
        4: ("dispatcher_crash:skip_affected_files_check_added_and_ticked_claims_waiting_card",
            "dispatcher_crash:skip_affected_files_check_default_yes_and_live_untick"),
    },
    "workflow": {
        1: (
            "agentcmds:kankan_question_routes_and_deletes_empty_branch",
            "qa_e2e:question_followup_handoff_and_make_task",
            "question_cards:question_done_while_working_goes_closing_then_idle",
        ),
        2: ("dispatcher_cycle:question_label_routed_to_impl_with_question_done",),
        3: (
            "agentcmds:analysis_done_forms_through_cli",
            "suspension:approval_tick_advances_or_completes_analysis_and_question_label_while_held_suspends",
            "agentcmds:revised_plan_waits_and_a_revision_replaces_the_attachment",
        ),
        4: (
            "analysis_steps:pre_ticked_approval_advances_without_waiting",
            "dispatcher_cycle:unheld_approval_tick_advances_and_completes",
        ),
        5: (
            "analysis_steps:file_name_ok",
            "agentcmds:analysis_done_forms_through_cli",
            "agentcmds:a_second_card_revising_a_topic_overwrites_its_files",
        ),
        6: (
            "launcher_activation:implementer_label_added_at_activation",
            "skill_texts:implementation_skill_requires_a_file_bullet_per_change",
            "agentcmds:implementation_done_destinations",
        ),
        7: (
            "choose_type:review_prefers_another_harness_unless_capped",
            "agentcmds:review_head_moved_refused",
            "agentcmds:review_changes_header_and_fourth_report_to_integration",
        ),
        8: (
            "dispatcher_cycle:label_type_no_longer_serving_removed_when_unheld",
            "launcher_activation:implementer_label_added_at_activation",
        ),
        9: (
            "integrate:integration_journey_and_failed_verify_returns_card",
            "integrate:third_test_failure_blocks",
            "convergence:leaving_blocked_resets_counters_and_analysis_in_analysis",
        ),
        10: ("integrate:docs_only_and_skip_options",),
        11: (
            "eligibility:eligibility_reason_order",
            "dispatcher_crash:active_overlapping_cards_finish_then_earlier_claim_goes_first",
            "dispatcher_crash:a_card_on_hold_frees_its_files_until_hold_is_removed",
            "overlap:cards_without_files_and_cards_that_are_not_tasks_overlap_nothing",
            "status:status_waiting_reasons_and_dependency_integrated_elsewhere",
            "dispatcher_crash:a_card_waiting_for_an_overlap_is_taken_once_the_earlier_card_leaves",
        ),
        12: ("integrate:two_integrators_one_main_moved",),
        13: ("block_resolve:block_with_merge_creates_blocked_worktree_and_resolve_done",),
        14: (
            "agentcmds:task_comments_mark_answers_block",
            "skill_texts:reviewer_skill_requires_following_the_users_block_answer",
        ),
        15: (
            "eligibility:eligibility_reason_order",
            "suspension:waitinguser_clean_task_released_directly_dirty_gets_request",
            "integrate:hold_added_after_verification_prevents_integration",
            "transitions:hold_after_integration_goes_to_done_with_revert_hint",
            "limits:hold_during_a_limit_is_queued_and_sent_on_resumption",
            "eligibility:hold_keeps_a_card_from_dispatch_in_each_phase",
        ),
        16: ("eligibility:dispatch_waits_for_a_description_in_each_phase",),
        17: (
            "eligibility:dependency_problems_make_the_card_wait",
            "agentcmds:dependent_card_analysed_then_waits",
            "dispatcher_cycle:complete_card_moves_when_dependency_done",
            "reconcile:reconcile_reports_missing_and_cyclic_dependencies",
        ),
        18: (
            "suspension:user_move_of_a_working_card_sends_the_request_once_and_never_moves_it_back",
            "convergence:record_follows_user_move",
            "convergence:moving_back_to_analysis_from_later_phase_resets_analysis_and_unticks",
        ),
        19: (
            "qa_answer:handoff_goes_to_the_top_of_normalization_when_used",
            "qa_answer:handoff_posts_the_summary_and_moves_the_card_to_the_bottom_of_analysis",
            "qa_e2e:question_followup_handoff_and_make_task",
            "question_cards:label_removed_while_working_prompts_once_the_agent_waits",
            "qa_answer:the_analyst_after_a_handoff_gets_the_summary_as_its_specification",
        ),
        20: (
            "qa_answer:long_answer_parts_complete_after_crash_at_each_part",
            "qa_answer:card_moved_or_on_hold_between_parts_gets_no_further_part",
        ),
        21: ("question_cards:committed_checkout_sets_error_and_next_card_discards",),
        22: (
            "cardsections:valid_targets",
            "cardsections:invalid_targets",
            "cardsections:duplicates_after_normalization",
            "cardsections:ordinary_headings",
            "cardsections:workflow_examples_delivery",
            "cardsections:partial_type_targets_reach_matching_types",
            "dispatcher_cycle:members_added_at_normalization_and_invalid_headings",
        ),
        23: (
            "notify:card_without_members_gets_admins_and_normal_members_but_not_kankan_or_observers",
            "notify:card_with_a_member_keeps_exactly_that_member",
            "notify:members_removed_by_the_user_are_never_added_back_and_nobody_is_mentioned",
            "launcher_activation:members_added_at_first_analyst_activation",
        ),
        24: (
            "suspension:prefix_follows_state_and_user_removal_not_undone",
            "prefix:wanted_prefix_by_state_and_cache",
            "reconcile:reconcile_leaves_a_normalized_card_the_user_moved",
            "reconcile:reconcile_fix_removes_a_stale_instance_prefix",
            "qa_answer:long_text_gets_numbered_parts_within_the_limit_and_one_mention_and_note",
        ),
        25: (
            "merge_request:merge_request_cards",
            "agentcmds:implementation_done_destinations",
            "skill_files:each_draft_names_the_commands_of_its_phase",
            "agentcmds:merge_request_with_edits_goes_to_review_unless_skip_review_is_ticked",
        ),
        26: (
            "integration_branches:integration_branch_journeys",
            "ibranches:create_branch_and_ownership_atomic",
            "task_json:task_integration_context",
            "launcher_activation:labelled_task_creates_its_integration_branch_and_card_branch_from_it",
        ),
        27: (
            "integration_branches:integration_branch_journeys",
            "overlap:started_card_on_other_integration_branch_does_not_block",
            "overlap:an_unstarted_card_waits_for_a_started_card_it_overlaps",
        ),
        28: (
            "ibranches:label_validity_cases",
            "dispatcher_cycle:integration_label_report_once_and_cleared",
        ),
        29: ("task_json:task_integration_context",),
        30: (
            "controlcards:control_card_created_and_moved_to_done_when_ahead_zero",
            "controlcards:control_card_tick_handled_once_after_crash",
            "controlcards:tick_after_the_earlier_request_is_done_is_refused",
        ),
        31: (
            "ibranches:reopen_strictly_behind_uses_default_tree",
            "ibranches:recreate_deleted_owned_branch_from_default_tip",
            "controlcards:control_card_created_and_moved_to_done_when_ahead_zero",
            "task_json:reopened_branch_gives_an_empty_context",
        ),
        32: (
            "merge_request:merge_request_cards",
            "merge_request:merge_request_in_normalization_and_branch_from_target",
            "question_cards:question_card_on_integration_branch_checkout",
        ),
        33: (
            "reconcile:reconcile_done_without_merge_except_user_closed_and_question",
            "transitions:hold_after_integration_goes_to_done_with_revert_hint",
        ),
        34: (
            "agentcmds:review_changes_header_and_fourth_report_to_integration",
            "skill_texts:teamreview_outcome_format",
        ),
        35: (
            "normalize:normalization_steps_and_stays",
            "suspension:user_move_of_a_working_card_sends_the_request_once_and_never_moves_it_back",
            "checklists:ensure_items_preserves_existing_ticks",
            "normalize:complete_card_gets_only_the_prefix_and_the_comment",
        ),
        36: (
            "normalize:hold_removed_routes_without_requiring_items",
            "agentcmds:analysis_done_forms_through_cli",
            "agentcmds:implementation_done_destinations",
            "agentcmds:analyst_handover_leaves_the_workflow_checklist_alone",
        ),
        37: (
            "e2e:analysis_through_done",
            "normalize:card_created_in_analysis_has_no_workflow_checklist",
            "agentcmds:implementation_done_destinations",
            "checklists:option_falls_back_to_workflow_default_with_dashes",
            "agentcmds:workflow_default_skips_review_for_a_card_without_workflow",
        ),
        38: (
            "normalize:normalization_steps_and_stays",
            "normalize:hold_removed_before_normalization_is_added_again",
            "normalize:normalization_off_or_list_archived_pauses",
            "doctor:doctor_recreates_archived_list_setting_card_instructions",
            "normalize:normalized_card_moved_to_implementation_by_hand_is_any_card_there",
        ),
        39: (
            "dispatcher_cycle:question_label_routed_to_impl_with_question_done",
            "merge_request:merge_request_in_normalization_and_branch_from_target",
            "normalize:merge_request_items_ticked_and_routed_to_impl_top",
            "merge_request:merge_request_cards",
            "controlcards:control_card_tick_handled_once_after_crash",
            "agentcmds:implementation_done_destinations",
            "agentcmds:merge_request_with_edits_goes_to_review_unless_skip_review_is_ticked",
        ),
        40: (
            "agentcmds:analysis_skips_and_automatic_approvals",
            "analysis_steps:all_skipped_bare_done_completes",
            "skill_files:each_draft_names_the_commands_of_its_phase",
        ),
        41: (
            "agentcmds:analysis_skips_and_automatic_approvals",
            "agentcmds:analysis_done_forms_through_cli",
        ),
        42: (
            "teamreview:skip_option_per_phase",
            "agentcmds:implementation_done_destinations",
        ),
        43: (
            "integrate:docs_only_and_skip_options",
            "integrate:integrate_refuses_unverified_and_unsynced",
            "task_json:task_policy_docs_only_and_skips",
        ),
        44: (
            "checklists:only_use_items_order_and_implementation_phase_name",
            "choose_type:choose_type_every_rule",
        ),
        45: (
            "agentcmds:analysis_skips_and_automatic_approvals",
            "agentcmds:implementer_auto_approves_the_checked_plan",
            "agentcmds:revised_plan_waits_and_a_revision_replaces_the_attachment",
            "agentcmds:revised_plan_preticked_continues",
            "agentcmds:revised_plan_is_awaited_once_and_never_without_a_plan",
        ),
        46: ("normalize:edited_workflow_defaults_apply_only_to_newly_normalized_cards",),
        47: (
            "integrate:no_changes_merge_request_integrates_without_verification",
            "integrate:no_changes_recognized_after_sync",
            "task_json:task_policy_no_changes_in_every_phase",
        ),
    },
    "workflowagents": {
        1: (
            "phase_settings:up_creates_the_cards_with_the_seeds_ticked",
            "up:up_validation_errors",
            "stop_start:start_runs_up_with_the_saved_configuration",
        ),
        2: (
            "phase_settings:change_applies_from_next_card_comment",
            "launcher_activation:claim_comment_names_type_display_and_skill_note",
        ),
        3: ("choose_type:choose_type_every_rule",),
        4: ("choose_type:three_cards_are_distributed_to_three_harnesses",),
        5: ("suspension:waitinguser_answer_resumes_beside_working_instance",),
        6: ("dispatcher_cycle:idle_management_stops_obsolete_type_and_extra_idle",),
        7: ("choose_type:review_prefers_another_harness_unless_capped",),
        8: (
            "phase_settings:change_applies_from_next_card_comment",
            "phase_settings:every_invalid_form_sets_error_once",
            "choose_type:choose_type_every_rule",
        ),
        9: (
            "phase_settings:optional_card_zero_or_one_tick_valid",
            "teamreview:teammates_exclude_own_harness_missing_and_rejected",
        ),
        10: (
            "phase_settings:rejected_check_sets_error_and_not_verified",
            "phase_settings:withdrawn_tick_reticks_value_in_force_before_delete",
        ),
        11: (
            "limits:limit_sets_resume_label_and_stale_limit_ignored",
            "limits:limit_label_tracks_missing_changed_and_restored_estimates",
            "limit_reassign:offer_without_a_reset_estimate_in_every_phase",
            "choose_type:choose_type_every_rule",
        ),
        12: (
            "login_e2e:logged_out_instance_keeps_its_card_and_resumes_after_the_login",
            "login:logged_out_codex_leaves_claude_types_available",
            "login:login_card_commands_by_admins_only",
            "login:device_login_and_check_recovery",
        ),
        13: ("limits:harness_prompt_becomes_question",),
        14: (
            "unrecognized_screen:screen_blocked_error_removed_on_recovery",
            "unrecognized_screen:keys_answer_sends_only_on_same_fingerprint",
            "unrecognized_screen:blocked_without_a_card_alerts_once_and_takes_no_card",
        ),
        15: (
            "limits:restarted_codex_gets_the_prompt_alone_once_ready",
            "launcher_delivery:prompt_unconfirmed_twice_sets_error_then_removal_retries_and_work_recovers",
        ),
        16: (
            "stop_start:stop_immediate_keeps_cards_and_comments",
            "stop_start:stop_disables_autostart_and_start_restores",
            "stop_start:stop_graceful_refuses_other_code",
        ),
        17: (
            "launcher_process:supervisor_restarts_then_gives_up_with_a3",
            "up:up_clears_gave_up_and_stale_stop_requested",
        ),
        18: ("codecheck:version_mismatch_error_and_comment_once", "agentcmds:code_mismatch_refused_first_with_alert"),
        19: (
            "alerts:repeats_replace_the_previous_comment_with_a_counter",
            "alerts:rate_limit_counts_suppressed_occurrences",
            "alerts:archived_card_is_recreated_at_the_top",
        ),
        20: (
            "unrecognized_screen:trust_answered_only_under_worktree_root",
            "adapters_v2:codex_retirement_notice_classified_as_known_and_model_check_disables_bundled_skills",
        ),
        21: ("limits:codex_prompt_only_when_ready_and_new_ignored_still_prompts",),
        22: ("limits:codex_trust_window_answered_then_first_prompt",),
    },
    "workflowskills": {
        1: (
            "skill_texts:each_phase_prompt_names_its_skill",
            "effective_skills:skill_show_header_comment_format_and_outside_any_project_prints_default",
        ),
        2: (
            "effective_skills:override_acceptance_the_claim_note_and_the_next_task_read_it",
            "launcher_activation:claim_comment_names_type_display_and_skill_note",
        ),
        3: ("effective_skills:extension_appended_after_marker_and_strips_extension_front_matter",),
        4: (
            "init:init_creates_eight_lists_in_order_and_tune_folder",
            "doctor:doctor_recreates_archived_list_setting_card_instructions",
            "tune_settings:ensure_structure_never_rewrites_what_exists_except_properties_documentation",
        ),
        5: ("effective_skills:two_projects_read_their_own_override",),
        6: (
            "phase_settings:optional_card_zero_or_one_tick_valid",
            "teamreview:teammates_exclude_own_harness_missing_and_rejected",
            "teamreview:snapshot_has_uncommitted_work_and_author_untouched",
            "skill_texts:teamreview_outcome_format",
        ),
        7: (),  # Live release check for a security finding that requires a user answer.
        8: ("agentcmds:uncommitted_spec_refused",),
        9: (
            "attachments:kankan_uploads_are_inputs_and_shared_across_phases",
            "attachments:attachment_rules",
        ),
        10: ("integrate:docs_only_and_skip_options",),
        11: (
            "task_json:task_integration_context",
            "agentcmds:implementation_done_destinations",
            "integration_branches:integration_branch_journeys",
        ),
        12: (
            "agentcmds:review_changes_header_and_fourth_report_to_integration",
            "skill_texts:teamreview_outcome_format",
        ),
    },
    "workflowops": {
        1: (
            "init:init_creates_eight_lists_in_order_and_tune_folder",
            "init:init_toggles_normalization",
            "init:init_without_terminal_asks_nothing_and_keeps_values",
            "normalize:normalization_off_or_list_archived_pauses",
            "doctor:doctor_restores_lists_without_normalization",
            "doctor:doctor_reports_tune_problems_and_stale_integration",
        ),
        2: (
            "init:init_takeover_lists_stranded",
            "reconcile:reconcile_fix_moves_stranded_to_analysis",
        ),
        3: (
            "board_version:v1_board_refuses_up_with_migrate_step",
            "status:status_on_a_version_1_board_names_migrate",
            "stop_start:stop_on_v1_board_stops_seats",
            "migrate:migrate_refuses_live_seat",
            "migrate:migrate_full",
            "migrate:migrate_interrupted_after_each_step_reruns_cleanly",
        ),
        4: ("board_version:v3_board_says_upgrade",),
        5: (
            "doctor:doctor_recreates_archived_list_setting_card_instructions",
            "doctor:doctor_recreates_a_setting_card_with_the_values_in_force",
            "doctor:doctor_no_fix_reports_a_missing_setting_card",
            "doctor:doctor_archives_a_login_card_left_without_reason",
        ),
        6: ("reconcile:reconcile_done_without_merge_except_user_closed_and_question",),
        7: (
            "reconcile:next_command_sees_user_and_kankan_moves",
            "boardreader_actions:check_item_actions_and_list_move_actions_are_live_and_unstored",
        ),
        8: (
            "destroy:destroy_refuses_while_agents_run",
            "destroy:destroy_wrong_phrase_changes_nothing",
            "destroy:destroy_empties_lists_and_removes_local_state_keeps_branches_tune_credentials",
            "destroy:destroy_interrupted_run_is_finished_by_the_next",
            "destroy:destroy_leaves_a_board_bound_to_another_clone_alone",
        ),
        9: (
            "board_version:version_runs_on_v1_board",
            "board_version:exempt_commands_need_no_project",
        ),
        10: (
            "status:status_and_doctor_show_integration_branches",
            "doctor:doctor_recreates_an_archived_control_card",
            "reconcile:reconcile_done_without_merge_except_user_closed_and_question",
            "init:init_takeover_lists_stranded",
            "destroy_run:destroy_then_init_keeps_the_branch_but_refuses_its_label",
        ),
        11: (
            "dispatcher_crash:twenty_parallel_assignments_one_succeeds",
            "dispatcher_crash:two_overlapping_unstarted_cards_not_both_assigned",
        ),
        12: (
            "fencing:recover_during_integrate_cannot_advance_branch",
            "fencing:force_release_during_integrate_cannot_advance_branch",
        ),
        13: ("up:ten_parallel_up_one_dispatcher_no_duplicate_instance",),
        14: (
            "launcher_process:supervisor_restarts_then_gives_up_with_a3",
            "launcher_resume:restart_reruns_the_after_lock_steps_and_writes_starting_with_its_task",
            "instances:orphan_child_killed_before_reuse",
            "instances:live_instance_never_recovered",
            "instances:boot_id_change_recovers",
            "instances:occupy_rotates_session_and_fences_old",
        ),
        15: ("session_names:same_instance_names_in_two_projects_do_not_interfere",),
        16: (
            "dispatcher_crash:assignment_crash_after_tx_recovered_by_idle_scan",
            "dispatcher_crash:assignment_crash_before_new_instance_start_restarts_it_once",
            "transitions:crash_at_each_transition_point_converges_once",
            "agentcmds:rerun_after_crash_recognizes_its_transition",
            "block_resolve:block_crash_at_each_step_resumes",
            "integrate:integrate_crash_after_tx_repaired_by_merges_on_main",
        ),
        17: (
            "transitions:failed_move_leaves_the_comment_pending",
            "launcher_resume:trello_failure_after_activation_keeps_the_task_and_retries",
        ),
        18: ("prepush_hook:pre_push_refuses_internal_refs_and_owned_branch",),
        19: (
            "session_names:airesumer_session_matching_both_prefixes",
            "session_names:airesumer_monitors_kankan_agents_even_when_the_prefix_changed",
        ),
        20: (
            "launcher_delivery:attached_user_typing_postpones_writes",
            "agentcmds:late_command_of_previous_task_has_no_effect",
            "status:adapter_check_file_runs_offline_on_v1_board",
        ),
        21: (
            "destroy:destroy_work_at_risk_prints_commands_and_needs_the_discard_phrase",
            "destroy_final:missing_checkout_with_staged_file_at_risk",
            "destroy:destroy_ignored_files_alone_ask_nothing",
        ),
        22: ("destroy:destroy_refuses_a_root_inside_the_state_directory_and_symbolic_links",),
        23: (
            "destroy:destroy_changes_during_the_questions_stop_the_run",
            "destroy:destroy_card_moved_out_survives_and_user_hooks_and_labels_stay",
        ),
        24: ("destroy:destroy_without_a_terminal_needs_every_phrase_and_hides_arguments",),
        25: (
            "init:init_asks_list_prefix_with_default",
            "init:init_prefix_answer_spacing_is_normalised",
            "init:init_prefix_change_renames_matching_lists",
            "init:init_prefix_none_and_back",
            "init:init_prefix_change_resumes_after_a_failed_rename",
            "init:init_prefix_change_adopts_old_titles",
            "doctor:doctor_leaves_list_names_alone",
            "doctor:doctor_recreates_a_deleted_list_and_label_with_new_ids_in_the_config",
            "migrate:migrate_carries_a_v1_list_prefix_over",
            "destroy_run:bare_list_names_are_not_reported_renamed",
        ),
    },
    "limit-reassign": {
        1: (
            "limit_reassign:offer_follows_the_stall_and_is_withdrawn_on_resume",
            "limit_reassign:passed_estimate_keeps_label_and_offer",
            "limit_reassign:login_stall_has_no_item_or_label",
            "limit_reassign:unconfirmed_logout_keeps_the_offer",
            "limit_reassign:logout_withdraws_the_offer_and_a_new_stall_gets_a_fresh_one",
        ),
        2: (
            "limit_reassign:tick_saves_work_releases_and_redispatches",
            "limit_reassign:agent_processes_are_stopped_through_the_handover_and_ended_at_retirement",
            "limit_reassign:accepted_operation_fences_old_commands_and_admin_release",
            "limit_reassign:a_released_conversation_stays_limited_with_its_marker_until_it_resumes",
        ),
        3: (
            "limit_reassign:unfinished_merge_is_discarded_and_clean_worktree_needs_no_commit",
            "limit_reassign:review_and_integration_keep_the_change_unchanged",
        ),
        4: (
            "limit_reassign:no_other_permitted_type_unticks_and_explains",
            "limit_reassign:conflicting_restrictions_permit_no_type",
        ),
        5: (
            "limit_reassign:stale_ticks_never_force_a_release",
            "limit_reassign:failed_withdrawal_is_retried_and_its_tick_never_acts",
            "limit_reassign:slow_acceptance_ends_the_window_and_continues_the_agent",
        ),
        6: (
            "limit_reassign:offer_without_a_reset_estimate_in_every_phase",
            "limit_reassign:question_offer_without_a_reset_estimate",
            "limit_reassign:replacement_activation_keeps_counters_and_card_history",
            "limit_reassign:approval_state_survives_the_reassignment",
            "limit_reassign:unanswered_question_is_taken_up_by_the_replacement",
            "limit_reassign:answered_question_waits_for_new_input_after_reassignment",
            "limit_reassign:revised_plan_wait_survives_the_reassignment",
            "limit_reassign:already_merged_card_is_never_reassigned",
        ),
        7: (
            "limit_reassign:interrupted_handover_completes_after_a_restart",
            "limit_reassign:board_cleanup_interrupted_is_retried_by_the_dispatcher",
            "limit_reassign:failed_handover_is_retried_live_without_a_restart",
            "limit_reassign:failed_release_read_is_retried_live",
        ),
        8: (
            "dirty_worktree:removal_drops_the_retirement_marker_of_an_instance_whose_launcher_ended",
            "dirty_worktree:removal_after_dropping_the_marker_keeps_a_dirty_old_checkout",
            "limit_reassign:a_stop_after_the_release_exits_without_waiting_for_the_limit",
        ),
        9: (
            "limit_reassign:integration_card_is_released_and_taken_by_codex",
            "limit_reassign:integration_recovery_before_acceptance_releases_nothing",
        ),
        10: (
            "limit_reassign:estimate_changes_keep_the_same_offer",
            "limit_reassign:failed_label_write_keeps_the_offer_and_is_retried",
            "limit_reassign:deleted_offer_is_not_recreated_by_estimate_changes",
            "limit_reassign:unknown_screen_keeps_label_and_offer",
            "limits:limit_label_tracks_missing_changed_and_restored_estimates",
        ),
        11: (
            "limit_reassign:instance_recovery_never_honours_the_old_tick",
            "limit_reassign:replaced_conversation_never_honours_the_old_tick",
            "limit_reassign:failed_handover_is_retried_live_without_a_restart",
            "limit_reassign:interrupted_handover_completes_after_a_restart",
        ),
    },
    "strong-weak": {
        1: ("up:up_partners_seed_clear_and_refusals", "up:up_preflight_covers_the_partners_harnesses"),
        2: (
            "phase_settings:optional_card_zero_or_one_tick_valid",
            "phase_settings:invalid_optional_card_reports_seed_origin",
            "phase_settings:effective_types_include_the_partners",
            "doctor:doctor_recreates_a_missing_partner_agents_card",
        ),
        3: ("partners:list_reports_available_types_left_out_ones_and_limits",),
        4: (
            "task_json:workflow_partners_follow_the_workflow_default_without_the_item",
            "task_json:workflow_partners_by_phase_and_kind_frozen_within_a_task",
            "partners:a_skipped_item_refuses_start_and_list_reports_it",
        ),
        5: (
            "partners:start_runs_a_partner_in_the_lead_worktree_and_wait_returns_when_it_ends",
            "partners:a_partner_of_another_harness_gets_the_brief_and_the_context_file",
            "partners:context_file_marks_card_data_lists_reports_and_holds_no_test_policy",
            "partner_runner:a_refused_fork_falls_back_to_brief_mode",
        ),
        6: (
            "partners:every_agent_command_from_a_partner_is_refused_and_changes_nothing",
            "partners:a_partner_without_the_variable_is_refused_by_ancestry",
        ),
        7: (
            "partner_runner:a_timeout_stops_the_partner_and_its_grandchildren",
            "partners_e2e:parallel_delegation_with_a_timeout_a_retry_a_takeover_and_the_outcome_note_before_done",
        ),
        8: (),
        9: (
            "partners:wait_returns_attention_on_hold_and_on_a_suspension",
            "partners:releasing_and_turn_ending_commands_refuse_while_a_partner_runs",
            "partner_ending:recovering_a_dead_instance_ends_its_partners_and_keeps_the_records",
            "partner_ending:shutdown_ends_every_partner_of_the_instance_before_its_tree",
            "launcher_resume:restart_ends_the_partners_of_the_earlier_agent_before_resuming",
        ),
        10: ("partners:a_usage_limit_fails_the_attempt_and_leaves_the_type_out",),
        11: (
            "partners:start_refuses_a_bad_brief_and_beyond_the_parallel_limit",
            "partners:concurrent_starts_never_exceed_the_limit",
        ),
        12: (
            "partners_e2e:parallel_delegation_with_a_timeout_a_retry_a_takeover_and_the_outcome_note_before_done",
            "partners_e2e:question_cards_delegate_nothing_and_plain_merge_can_delegate_tests",
        ),
    },
    "partner-continue": {
        1: (
            "partners:continue_preserves_reports_and_exposes_chain_in_wait",
            "partners:fork_continuation_reuses_only_the_partner_session",
            "partners:a_devin_partner_gets_the_brief_without_an_effort_and_its_output_is_the_report",
        ),
        2: ("partners:continue_preserves_reports_and_exposes_chain_in_wait",
            "partners:continue_serializes_the_chain_before_checking_parallel_slots"),
        3: ("partners:continue_serializes_the_chain_before_checking_parallel_slots",
            "partner_runner:timed_out_kept_session_can_be_continued"),
        4: ("partners:continue_serializes_the_chain_before_checking_parallel_slots",),
        5: ("partners:a_devin_partner_gets_the_brief_without_an_effort_and_its_output_is_the_report",),
        6: ("partner_runner:codex_continuation_classifies_real_diagnostics_before_resume_refusal",),
        7: ("partners:continue_preserves_reports_and_exposes_chain_in_wait",),
        8: ("partners:continue_serializes_the_chain_before_checking_parallel_slots",
            "partners:continue_obeys_hold_parallel_limit_and_partner_command_refusal",
            "partners:teardown_fences_new_attempts_even_before_the_first_partner"),
        9: ("partner_runner:refused_continuation_does_not_fall_back_to_a_new_session",
            "partner_runner:codex_continuation_classifies_real_diagnostics_before_resume_refusal"),
        10: ("skill_texts:partner_skill_continues_a_session_for_corrections",
             "partners_e2e:continuation_counts_as_a_separate_attempt_before_done"),
        11: ("partner_ending:end_task_ends_the_task_partners_and_deletes_their_directory",
             "partner_ending:final_only_session_is_in_stop_inventory_and_cleaned",
             "partner_ending:reconcile_and_destroy_end_the_partners_of_instances_that_no_longer_exist",
             "partner_ending:shared_session_cleanup_preserves_lead_and_retries_failure",
             "partner_runner:codex_cleanup_recovers_the_thread_id_and_only_deletes_its_exact_rollout"),
    },
    "approval-wait": {
        1: ("approval_wait:a_silent_turn_returns_to_its_approval_wait_and_the_next_comments_arrive",),
        2: (
            "approval_wait:a_silent_turn_returns_to_its_approval_wait_and_the_next_comments_arrive",
            "approval_wait:a_tick_during_the_reply_is_consumed_before_the_pending_comments",
        ),
        3: ("approval_wait:outside_an_approval_step_the_inactivity_rule_applies",),
        4: ("approval_wait:a_turn_that_did_work_keeps_the_inactivity_rule",),
        5: (
            "approval_wait:explicit_wait_needs_no_grace",
            "agentcmds:wait_returns_to_each_analysis_approval_and_changes_nothing",
            "agentcmds:wait_at_the_revised_plan_and_its_refusals",
        ),
        6: ("approval_wait:a_turn_that_did_work_keeps_the_inactivity_rule",),
        7: ("approval_wait:signals_holds_moves_and_later_writes_go_before_the_recovery",),
        8: ("agentcmds:a_question_during_an_approval_then_a_new_hand_over",),
    },
    "claude-model-checks": {
        1: ("model_check_limits:incident_limit_clears_the_false_rejection_alerts_once_and_recovers_on_the_same_version",
            "model_check_limits:the_incident_output_is_the_monthly_spend_limit_without_the_other_limits_reset",
            "choose_type:a_model_check_usage_limit_pauses_its_harness_and_names_the_cause"),
        2: ("model_check_limits:incident_limit_clears_the_false_rejection_alerts_once_and_recovers_on_the_same_version",),
        3: ("model_check_limits:explicit_rejection_after_a_version_change_sets_error_with_each_cards_guidance",
            "model_check_limits:confirmed_logout_goes_to_the_login_handling_and_is_checked_again_after_recovery"),
    },
    "fast-poll": {
        1: ("fastpoll:f9_1_a_run_of_changes_is_judged_at_the_fast_interval",
            "fastpoll:f9_1_outside_a_window_the_usual_interval_holds"),
        2: ("fastpoll:f9_2_a_comment_opens_a_window_on_a_setting_card",
            "fastpoll:f9_2_a_tick_on_partner_agents_opens_a_window_and_a_later_tick_is_judged_fast"),
        3: ("fastpoll:f9_3_the_window_closes_without_activity",),
        4: ("fastpoll:f9_4_kankans_own_changes_open_no_window",
            "fastpoll:kankan_account_and_marked_comments_open_nothing",
            "fastpoll:f9_4_a_doctor_retick_of_a_withdrawn_item_opens_no_window"),
        5: ("fastpoll_step:f9_5_control_tick_handled_within_one_fast_step_and_untick_does_not_extend",
            "fastpoll_step:dispatcher_loop_runs_the_fast_step_every_interval_and_stops_at_once"),
        6: ("fastpoll_step:f9_6_control_card_moved_to_done_closes_its_window",
            "fastpoll_step:f9_6_card_leaving_the_kankan_list_loses_its_window"),
        7: ("fastpoll:f9_7_description_label_and_comment_edits_open_nothing",),
        8: ("fastpoll:f9_8_other_cards_never_have_a_window",),
        9: ("fastpoll_step:f9_9_failure_backs_off_and_the_window_still_expires",
            "fastpoll_step:f9_9_a_429_waits_and_sends_no_fast_check_meanwhile"),
        10: ("fastpoll_step:f9_10_all_windows_cost_one_snapshot_and_one_activity_read",),
        11: ("fastpoll:f9_11_window_seconds_zero_clears_windows_and_reads_nothing",
             "fastpoll:f9_11_fast_poll_seconds_sets_the_interval_and_the_feature_returns"),
        12: ("status:f9_12_status_lists_an_open_fast_poll_window_until_it_closes",),
        13: ("fastpoll:f9_13_a_first_change_noticed_late_still_opens_a_window_that_catches_the_next_tick",
             "fastpoll:activity_older_than_the_window_still_opens_a_window_counted_from_noticing"),
        14: ("fastpoll:f9_14_an_activity_older_than_the_horizon_opens_no_window_and_is_judged_by_the_usual_poll",
             "fastpoll:activity_older_than_the_opening_horizon_opens_nothing"),
    },
    "fast-poll-indicator": {
        1: ("fastpoll:ac1_the_indicator_is_added_once_and_removed_at_expiry",),
        2: ("fastpoll_step:ac2_overlapping_windows_each_remove_their_own_indicator",),
        3: ("fastpoll:ac3_disabling_moving_or_archiving_removes_the_indicator_until_a_new_window",),
        4: ("fastpoll:ac4_cleanup_keeps_a_saved_title_edit_and_another_prefix",
            "fastpoll_step:ac4_a_fire_of_the_user_survives_cleanup"),
        5: ("fastpoll_step:ac5_the_final_windows_expiry_cleans_up_on_both_paths",
            "fastpoll_step:ac5_an_outage_across_expiry_is_retried_until_the_indicator_is_gone",
            "fastpoll_step:ac5_a_window_opening_before_the_cleanup_retry_keeps_one_indicator"),
        6: ("fastpoll:ac6_a_setting_ticked_under_the_indicator_is_judged_at_the_fast_interval",
            "fastpoll:ac6_adding_and_removing_the_indicator_never_opens_or_extends_a_window",
            "settingtree_board:ac6_the_rename_does_not_delay_the_judgement_of_an_unchanged_choice",
            "settingtree_board:ac6_a_later_checklist_edit_under_the_indicator_is_judged",
            "settingtree_board:ac6_the_rename_is_not_confirmed_but_a_users_round_trip_is",
            "settingtree_board:ac6_a_read_of_the_decorated_name_completing_after_removal_is_still_recognized"),
    },
    "setting-confirmation": {
        1: ("setting_confirmation:1_the_sidekick_ticked_again_is_confirmed_with_every_full_type",),
        2: ("setting_confirmation:2_a_quick_untick_and_tick_is_confirmed",),
        3: ("setting_confirmation:3_a_change_and_a_round_trip_give_only_the_applied_comment",),
        4: ("setting_confirmation:4_a_choice_in_progress_waits_and_its_completion_is_confirmed",
            "setting_confirmation:4_a_choice_in_progress_delays_the_confirmation_of_another_checklist"),
        5: ("setting_confirmation:5_a_repaired_card_gets_the_fixed_comment_only",),
        6: ("setting_confirmation:6_up_naming_the_ticked_types_posts_nothing",
            "setting_confirmation:6_a_withdrawn_type_is_rewritten_without_an_unchanged_comment"),
        7: ("setting_confirmation:7_a_comment_of_the_user_posts_nothing",),
        8: ("setting_confirmation:8_an_emptied_optional_checklist_is_left_out_of_the_list",),
    },
    "setting-tree": {
        1: ("settingtree:read_complete_shows_only_the_path",
            "settingtree:codex_single_family_is_automatic_and_starts_at_the_version"),
        2: ("settingtree_board:untick_tick_and_effort_lead_to_a_new_type",
            "settingtree_board:fast_step_answers_and_kankan_writes_do_not_extend_the_window",
            "settingtree:untick_middle_item_orphans_the_levels_below"),
        3: ("settingtree_board:untick_tick_and_effort_lead_to_a_new_type",
            "settingtree:tick_of_the_open_level_after_unticked_siblings_extends_the_path",
            "settingtree:complete_path_applies_its_type",
            "settingtree:own_rewrite_is_judged_by_the_user_activity",
            "settingtree_board:kankans_rewrite_does_not_delay_the_judgement_of_the_users_effort"),
        4: ("settingtree:untick_first_item_empties_the_path",
            "settingtree_board:orphans_below_an_untick_are_deleted"),
        5: ("settingtree:claude_never_shows_a_variant_level",
            "settingtree:untick_first_item_empties_the_path"),
        6: ("settingtree:choice_in_progress_keeps_the_value_in_force",
            "status:setting_tree_status_shows_a_choice_in_progress"),
        7: ("settingtree:empty_optional_card_means_none_and_is_applied",
            "phase_settings:optional_card_zero_or_one_tick_valid"),
        8: ("settingtree:two_ticks_give_error_and_keep_the_value",
            "settingtree_board:two_ticks_are_left_alone_until_one_is_unticked"),
        9: ("settingtree_board:fast_step_answers_and_kankan_writes_do_not_extend_the_window",),
        10: ("phase_settings:up_creates_the_cards_with_the_seeds_ticked",
             "phase_settings:later_up_ticks_another_seed_and_the_same_seed_changes_nothing"),
        11: ("phase_settings:withdrawn_tick_reticks_value_in_force_before_delete",
             "phase_settings:withdrawn_value_in_force_reticks_the_seed",
             "doctor:doctor_refresh_updates_the_setting_cards_in_the_same_run",
             "settingtree_board:doctor_drops_a_withdrawn_option_of_the_open_level"),
        12: ("settingtree_board:flat_board_with_one_tick_becomes_its_path_without_comment",
             "settingtree_board:flat_board_with_several_ticks_takes_the_value_in_force",
             "settingtree_board:flat_phase_checklist_without_tick_becomes_the_empty_tree",
             "settingtree_board:flat_team_review_with_one_tick_keeps_the_teammate",
             "settingtree_board:interrupted_conversion_is_judged_flat_and_completed_next"),
        13: ("settingtree:base_in_a_mixed_version",),
    },
    "reconcile-fix": {
        1: ("reconcile:remedy_start_kankan_groups_the_stopped_instances",),
        2: ("reconcile:remedy_with_the_dispatcher_running_and_given_up",),
        3: ("reconcile:remedy_recover_release_and_stranded",),
        4: ("reconcile:fix_prints_what_remains_and_ends_clean",),
        5: ("reconcile:report_mode_remedies",),
        6: ("reconcile:json_gives_every_issue_a_remedy",),
        7: ("doctor:reconcile_step_starts_kankan_first_when_it_is_not_running",),
    },
    "resume-prompt": {
        1: ("resume_prompt:resume_with_nobody_attached_is_not_an_answer",
            "resume_prompt:a_turn_with_no_typing_since_the_wait_is_not_an_answer"),
        2: ("resume_prompt:resume_typed_by_an_attached_user_is_not_an_answer_either",),
        3: ("resume_prompt:another_prompt_typed_by_an_attached_user_answers_as_today",
            "resume_prompt:a_forwarded_paste_is_not_a_resume_prompt"),
        4: ("resume_prompt:a_resume_prompt_at_an_approval_wait_accepts_nothing",
            "resume_prompt:a_resume_prompt_after_an_approval_wait_recovery_keeps_the_wait"),
        5: ("resume_prompt:a_limit_after_ask_then_resume_keeps_the_question_open",
            "resume_prompt:a_limit_with_the_ask_turn_ended_then_resume_is_no_answer"),
        6: ("resume_prompt:a_limit_before_any_question_resumes_the_work_as_today",),
        7: ("resume_prompt:a_resume_prompt_on_a_question_card_starts_no_turn",),
        8: ("resume_prompt:resume_with_nobody_attached_is_not_an_answer",),
        9: ("resume_prompt:a_comment_posted_during_the_resume_turn_is_forwarded_when_ready",),
    },
    "devin-harness": {
        1: ("devin_board:without_devin_nothing_changes_and_its_types_are_refused",
            "doctor:doctor_has_no_devin_catalog_check_where_devin_is_not_installed"),
        2: ("devin_board:installed_devin_gets_its_checklists_and_a_free_path",
            "devin_catalog:names_of_the_functional_examples"),
        3: ("devin_board:a_fusion_path_and_a_single_path_on_the_implementation_card",),
        4: ("devin_settings:a_given_name_renames_the_type_in_force_once",
            "devin_settings:an_invalid_name_stops_devin_and_nothing_else"),
        5: ("models_cmd:free_catalog", "devin_board:an_unread_catalog_offers_no_devin_type",
            "doctor:doctor_warns_when_devin_s_catalog_was_never_read"),
        6: ("devin_settings:a_model_that_changes_cost_moves_to_its_new_path",
            "devin_settings:a_moved_path_is_written_without_a_comment",
            "devin_settings:a_model_gone_from_the_catalog_is_withdrawn"),
        7: ("devin_catalog_refresh:review_prefers_another_maker_then_another_harness",),
        8: ("teamreview:a_teammate_running_the_callers_model_is_skipped_with_a_note",),
        9: ("partners:a_devin_partner_gets_the_brief_without_an_effort_and_its_output_is_the_report",
            "partners:a_devin_lead_gives_its_devin_partner_a_brief_for_want_of_a_fork_template"),
        10: ("devin_settings:a_type_chosen_while_free_is_refused_once_paid_and_accepted_by_up",
             "devin_catalog_refresh:a_type_refused_for_its_cost_takes_no_card",
             "status:a_free_devin_type_is_marked_after_its_description_not_in_the_assignment"),
        11: ("devin_catalog_refresh:a_failed_reading_keeps_the_catalog_and_is_not_retried_within_an_hour",
             "doctor:doctor_warns_when_the_last_reading_is_older_than_two_days"),
        12: ("login:devin_terminal_only_login",),
        13: ("devin_model_check:the_sandbox_links_only_the_credentials_into_a_private_home",
             "devin_model_check:the_check_runs_devin_in_that_home_with_the_model_uid_and_no_effort"),
    },
    "devin-delivery": {
        1: (
            "launcher_delivery:a_devin_draft_gets_one_submit_only_retry_then_the_delivery_error",
            "launcher_delivery:removing_the_delivery_error_with_the_same_draft_allows_a_fresh_pair_of_submit_only_attempts",
            "adapters_v2:submit_delay_seconds_is_validated_and_kept_when_an_override_omits_it",
            "tmux:paste_waits_the_submit_delay_before_a_nonempty_submit_key",
        ),
        2: (
            "launcher_delivery:a_manual_submit_before_the_retry_is_acknowledged_once",
            "launcher_delivery:an_edited_or_uncertain_draft_is_left_untouched",
            "launcher_delivery:an_edited_devin_forward_with_changed_words_is_not_acknowledged",
            "unrecognized_screen:a_manual_submit_during_a_screen_block_is_not_resent",
        ),
        3: (
            "launcher_stop:an_unsent_initial_prompt_is_given_back_on_graceful_stop_hold_and_move",
            "launcher_delivery:unsent_devin_release_rechecks_the_frozen_process_and_worktree",
            "launcher_resume:an_uncertain_forward_after_a_restart_waits_for_manual_delivery",
        ),
        4: (
            "launcher_stop:a_blocked_started_task_ends_the_graceful_stop_and_resumes_on_start",
            "launcher_delivery:graceful_stop_allows_the_started_devin_forward_to_retry",
            "stop_start:stop_state_line_prioritizes_screen_block",
            "stop_start:stop_report_includes_observed_reason",
        ),
        5: ("suspension:repeated_board_checks_log_one_suspend_requested",
            "launcher_delivery:cancelled_hold_rearms_a_devin_forward_retry"),
        6: (),
    },
    "devin-echo": {
        1: ("launcher_delivery:a_devin_task_prompt_is_confirmed_in_each_layout",
            "launcher_resume:the_prompt_of_a_resumed_devin_task_is_confirmed",
            "launcher_delivery:a_devin_forward_is_confirmed_in_each_layout"),
        2: ("launcher_delivery:a_devin_forward_is_confirmed_in_each_layout",
            "launcher_delivery:a_devin_forward_submitted_with_other_line_breaks_is_acknowledged",
            "launcher_resume:an_uncertain_forward_after_a_restart_waits_for_manual_delivery"),
        3: ("launcher_delivery:an_unknown_devin_layout_is_confirmed_by_the_working_composer",
            "launcher_delivery:terminal_use_keeps_an_unknown_devin_layout_unconfirmed",
            "launcher_delivery:board_keys_changed_unknown_devin_forward_is_not_confirmed",
            "launcher_delivery:board_enter_confirms_unchanged_devin_forward_by_echo"),
        4: ("launcher_delivery:an_edited_devin_forward_with_changed_words_is_not_acknowledged",
            "launcher_delivery:an_old_echo_of_the_same_text_does_not_confirm_a_new_draft",
            "launcher_delivery:devin_excerpt_draft_is_not_acknowledged",
            "launcher_delivery:old_working_box_above_unknown_controls_does_not_confirm_forward",
            "adapters_v2:devin_working_excerpt_inside_draft_is_not_composer"),
        5: ("launcher_delivery:a_devin_forward_with_an_ambiguous_line_break_gets_no_retry",),
        6: ("adapters_v2:devin_last_submitted_prompt_reads_whole_block",
            "resume_prompt:devin_typed_resume_and_multiline_answer",
            "resume_prompt:devin_clipped_multiline_answer_ends_the_wait",
            "resume_prompt:devin_history_failure_defers_resume_decision",
            "resume_prompt:devin_typed_resume_at_or_above_the_top_of_the_pane_keeps_the_wait"),
        7: (),
    },
    "thorough-review": {
        1: ("skill_texts:reviewer_skill_reports_every_problem",
            "effective_skills:skill_show_header_comment_format_and_outside_any_project_prints_default"),
        2: ("skill_texts:reviewer_skill_opens_each_objection_with_a_summary",
            "effective_skills:skill_show_header_comment_format_and_outside_any_project_prints_default"),
        3: (),
        4: ("agentcmds:review_changes_header_and_fourth_report_to_integration",
            "effective_skills:override_replaces_and_keeps_shipped_front_matter_when_missing"),
        5: ("skill_texts:user_manual_describes_thorough_review_reports",),
        6: ("skill_texts:reviewer_skill_repeats_complete_passes",
            "effective_skills:skill_show_header_comment_format_and_outside_any_project_prints_default"),
        7: ("skill_texts:reviewer_skill_follows_related_problems_and_earlier_answers",),
        8: ("skill_texts:reviewer_skill_reports_its_passes",
            "effective_skills:skill_show_header_comment_format_and_outside_any_project_prints_default"),
        9: (),
        10: ("skill_texts:user_manual_describes_repeated_review_passes",),
    },
    "inspector": {
        1: (
            "inspector_dispatch:the_failed_harness_is_excluded_and_ties_go_by_name",
            "inspector_dispatch:an_actionable_run_publishes_one_linked_fix_card",
            "inspector_publish:normalization_destination_gets_no_forced_items",
            "inspector:agent_fail_passes_the_attempt_that_failed",
        ),
        2: (
            "inspector_dispatch:tiers_fall_back_to_implementation_then_any_type",
            "inspector_dispatch:unavailable_candidates_are_skipped_with_their_reason",
            "inspector_dispatch:status_lists_waiting_inspections",
        ),
        3: (
            "inspector:convergence_and_branch_reports_have_no_agent",
            "inspector:no_agent_attempt_records_why_there_is_no_screen",
            "inspector_publish:screen_evidence_falls_back_to_the_inspectors_transcript",
            "inspector_dispatch:an_unknown_failed_harness_gets_one_comment_and_no_run",
        ),
        4: (
            "inspector:a_label_added_by_hand_opens_nothing",
            "inspector:a_control_card_opens_nothing",
            "inspector:a_recorded_fix_card_or_an_in_flight_marker_opens_nothing",
            "inspector:cards_outside_the_eligible_lists_open_nothing",
        ),
        5: ("inspector_dispatch:hold_and_a_closed_destination_explain_the_wait",),
        6: (
            "inspector_dispatch:one_unexpected_exit_is_retried_then_the_second_fails",
            "inspector_dispatch:an_inconclusive_run_comments_and_creates_no_card",
            "inspector_publish:a_fix_needing_an_external_action_names_who_can_act",
        ),
        7: (
            "inspector:a_second_report_while_the_label_is_present_opens_nothing",
            "inspector_dispatch:removing_error_closes_the_inspection_and_stops_its_run",
            "inspector_dispatch:moving_the_source_out_of_the_eligible_lists_closes_it",
            "inspector_dispatch:a_created_fix_card_survives_the_recovery_of_its_source",
        ),
        8: (
            "inspector_publish:replay_after_a_crash_between_steps_completes_without_duplicates",
            "inspector_publish:an_ambiguous_create_is_never_sent_twice_and_is_adopted_by_marker",
            "inspector:hand_removal_then_a_kankan_write_ends_the_old_occurrence_and_opens_a_new_one",
        ),
        9: (
            "inspector_publish:render_quotes_evidence_redacts_and_keeps_the_marker",
            "inspector:error_write_opens_one_occurrence_with_redacted_evidence",
        ),
        10: ("inspector_publish:analysis_destination_publishes_a_complete_card_once",),
        11: (
            "inspector_publish:the_tenth_open_card_stops_creation_until_one_leaves",
            "inspector_publish:normalization_to_analysis_frees_a_slot",
            "inspector_publish:a_card_that_left_and_came_back_between_polls_is_out",
        ),
        12: (
            "inspector:off_by_default_writes_the_label_and_touches_nothing_else",
            "inspector_dispatch:turned_off_keeps_queued_inspections_waiting",
            "inspector_dispatch:turned_off_still_finishes_an_existing_fix_card",
        ),
    },
    "partner-tests": {
        1: ("skill_texts:partner_test_runs_and_outcome_order",),
        2: ("skill_texts:partner_test_runs_and_outcome_order",),
        3: (
            "skill_texts:partner_test_runs_and_outcome_order",
            "partners:the_prompts_hold_the_test_run_paragraph_and_the_lead_wording",
        ),
        4: ("partners_e2e:review_test_attempt_keeps_clean_commit_and_blocks_changes",),
        5: ("partners_e2e:integration_test_attempt_blocks_integrate_and_retests_after_sync",),
        6: (
            "partners:every_partner_subcommand_works_in_review_and_integration",
            "partners:the_new_releasing_commands_refuse_while_a_partner_runs",
            "partners_e2e:hold_stops_review_test_attempt_before_yield",
            "partner_ending:end_task_ends_the_partners_of_a_reviewer_and_an_integrator",
            "partner_ending:recovering_a_dead_reviewer_or_integrator_ends_its_partners_and_keeps_the_records",
            "partner_ending:an_immediate_stop_ends_the_attempts_of_a_reviewer_and_an_integrator",
            "limit_reassign:a_stalled_integrators_reassignment_waits_for_its_partner_runner",
        ),
        7: ("partners_e2e:question_cards_delegate_nothing_and_plain_merge_can_delegate_tests",),
        8: (
            "task_json:workflow_partners_in_review_and_integration_follow_their_own_item",
            "partners:start_is_refused_naming_the_phases_item_when_it_is_ticked",
        ),
        9: ("partners:the_prompts_hold_the_test_run_paragraph_and_the_lead_wording",),
        10: ("partners:a_usage_limit_fails_the_attempt_and_leaves_the_type_out",),
        11: ("partners_e2e:an_integrator_follows_a_policy_changed_after_a_reread",),
        12: ("partners_e2e:hold_stops_implementation_test_attempt_before_yield",),
        13: (
            "tune_settings:the_partner_items_of_review_and_integration_are_workflow_defaults",
            "task_json:workflow_partners_of_a_phase_follow_its_workflow_default",
            "task_json:workflow_partners_in_review_and_integration_follow_their_own_item",
            "partners_e2e:review_skip_does_not_disable_implementation_partner",
        ),
        14: ("skill_texts:partner_skill_judges_load_on_evidence",),
        15: ("skill_texts:partner_skill_judges_load_on_evidence",),
    },
    "obsolete-labels": {
        1: ("doctor:doctor_deletes_the_obsolete_labels",),
        2: ("labels:is_dynamic", "doctor:doctor_deletes_labels_of_withdrawn_models_and_absent_harnesses"),
        3: ("labels:obsolete_labels_are_those_no_card_carries", "doctor:doctor_keeps_labels_that_any_card_carries"),
        4: ("labels:is_dynamic", "doctor:doctor_keeps_labels_that_are_not_dynamic"),
        5: ("doctor:doctor_no_fix_and_offline_delete_no_label",),
        6: ("doctor:doctor_deletes_no_label_without_all_archived_cards",),
        7: ("doctor:doctor_reports_the_labels_deleted_before_the_board_stops_answering",),
    },
    "review-skip": {
        1: ("skiprules:default_value_gives_the_two_rules",
            "task_json:workflow_skip_objections_follows_the_setting_at_each_read"),
        2: ("task_json:workflow_skip_objections_follows_the_setting_at_each_read",
            "tune_settings:skip_rules_setting_is_a_review_row_parsed_into_rules"),
        3: ("skiprules:invalid_values_are_refused",
            "tune_settings:invalid_skip_rules_take_the_default_and_are_reported",
            "status:status_reports_invalid_skip_rules",
            "doctor:doctor_reports_invalid_skip_rules_as_a_settings_check"),
        4: ("skill_texts:implementation_skill_skips_low_value_objections_before_judging",),
        5: ("skill_texts:reviewer_skill_does_not_raise_skipped_problems_again",),
        6: (),
        7: ("skill_texts:user_manual_describes_skipped_objections",
            "acceptance_index:config_reference_matches_settings"),
    },
    "harness-enable": {
        1: ("phase_settings:first_up_seeds_the_switches_on_every_card",
            "devin_board:installed_devin_gets_its_checklists_and_a_free_path"),
        2: ("settingtree_board:switch_untick_disables_and_retick_restarts_the_choice",
            "dispatcher_cycle:disabled_harness_idle_exits_while_its_holder_keeps_the_card_and_label_is_removed"),
        3: ("dispatcher_cycle:disabled_harness_idle_exits_while_its_holder_keeps_the_card_and_label_is_removed",
            "phase_settings:removed_harness_checklist_stays_disabled_while_a_holder_keeps_its_card"),
        4: ("settingtree_board:switch_untick_disables_and_retick_restarts_the_choice",
            "status:disabled_and_not_in_use_status_lines_without_a_duplicate_progress_line"),
        5: ("choose_type:serving_order_and_default_maximum_of_card_only_harnesses",
            "status:card_only_harness_has_maximum_five_and_the_phase_line_round_trips"),
        6: ("settingtree_board:undo_untick_before_the_tree_step_leaves_the_path_untouched",
            "settingtree_board:undo_untick_after_the_items_are_deleted_restarts_without_applying_disabled"),
        7: ("phase_settings:up_without_arguments_and_keep_switches",
            "stop_start:stop_then_start_keeps_the_switches_enabled_on_the_cards"),
        8: ("phase_settings:up_phase_and_empty_optional_lists_set_switches",
            "up:up_prints_effective_values_and_the_harnesses_it_disables"),
        9: ("phase_settings:up_phase_and_empty_optional_lists_set_switches",),
        10: ("settingtree_board:disabling_an_optional_harness_removes_the_teammate_until_a_new_choice",),
        11: ("phase_settings:disabling_every_harness_reports_no_agent_type",
             "dispatcher_cycle:unserved_phase_waits_and_a_card_is_taken_after_enabling"),
        12: ("settingtree_board:a_deleted_switch_is_recreated_ticked_in_use_and_unticked_when_disabled",),
        13: ("phase_settings:record_installed_marks_missing_program_once_and_recovers",
             "phase_settings:record_installed_error_is_removed_when_the_harness_is_disabled"),
        14: ("settingtree_board:existing_board_upgrade_adds_switches_without_changing_values_or_commenting",
             "settingtree_board:existing_board_conversion_disables_a_stale_harness_up_left_out"),
        15: ("cardsections:agent_headings_and_instructions_accept_a_harness_disabled_everywhere",
             "normalize:only_use_items_follow_the_serving_harnesses"),
        16: ("skill_texts:user_manual_says_card_choices_are_temporary",),
    },
    "kankan-path": {
        1: ("build:a_task_and_a_note_through_the_copy_are_handed_over",),
        2: ("build:a_skill_shown_through_the_copy_is_the_launchers",),
        3: ("build:a_card_added_through_the_copy_is_created_once",),
        4: ("build:an_upgrade_is_reported_with_the_installed_version",),
        5: ("build:a_launchers_kankan_that_cannot_run_is_a_refusal",
            "agentcmds:an_interpreter_that_cannot_start_leaves_the_refusal"),
        6: ("build:other_commands_and_no_agent_run_the_copy", "agentcmds:other_commands_never_hand_over"),
        7: ("build:own_code_runs_the_copy",),
    },
    "doctor-version": {
        1: ("doctor:running_version_names_the_dispatcher_and_the_instances_on_an_older_kankan",),
        2: ("doctor:running_version_of_the_dispatcher_alone",),
        3: ("doctor:running_version_with_the_same_version_and_different_files",),
        4: ("doctor:running_version_ok_when_everything_runs_this_kankan",),
        5: ("stop_start:doctor_running_version_after_a_stop",
            "codecheck:running_identities_leaves_out_what_is_not_running"),
        6: ("doctor:running_version_groups_the_different_kankan",),
    },
}

SECTIONS = {'workflow': 15, 'workflowagents': 12, 'workflowskills': 9, 'workflowops': 10, 'strong-weak': 10, 'approval-wait': 3,
            'claude-model-checks': 3, 'fast-poll': 9, 'setting-tree': 8, 'setting-confirmation': 4,
            'reconcile-fix': 5, 'resume-prompt': 5, 'devin-harness': 12, 'partner-continue': 7, 'thorough-review': 6,
            'partner-tests': 7, 'inspector': 4, 'devin-delivery': 5, 'devin-echo': 5, 'fast-poll-indicator': 3, 'skip-affected-files': 3,
            'limit-reassign': 5, 'doctor-output': 5, 'done-prefix': 4,
            'obsolete-labels': 6, 'review-skip': 8, 'harness-enable': 11, 'kankan-path': 6, 'doctor-version': 5}
SECTION_TITLES = {'done-prefix': 'Acceptance checks', 'devin-delivery': 'Acceptance scenarios', 'fast-poll-indicator': 'Acceptance checks', 'skip-affected-files': 'Acceptance scenarios'}
LIVE_CHECKS = {("workflowskills", 7): "Security finding and user decision",
               ("strong-weak", 8): "Partner cache check",
               ("thorough-review", 3): "Thorough review report",
               ("thorough-review", 9): "Repeated review passes",
               ("review-skip", 6): "Skipped review objections",
               ("devin-delivery", 6): "Devin delivery and live prompt delivery",
               ("devin-echo", 7): "Devin delivery and live prompt delivery"}

@cache
def _test_functions(module: str) -> set[str]:
    path = ROOT / "tests" / f"test_{module}.py"
    assert path.is_file(), f"Missing test module: {path.name}"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    return {node.name for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}


def test_acceptance_index_has_every_number() -> None:
    assert ACCEPTANCE.keys() == SECTIONS.keys()
    for spec, section in SECTIONS.items():
        path = ROOT / "aispecs" / f"{spec}_spec_functional.md"
        text = path.read_text(encoding="utf-8")
        _, heading, rest = text.partition(f"## {section}. {SECTION_TITLES.get(spec, 'Acceptance tests')}\n")
        assert heading, path
        scenarios = rest.split("\n## ", 1)[0]
        numbers = {int(number) for number in re.findall(r"^(\d+)\.", scenarios, re.MULTILINE)}
        assert numbers, path
        assert set(ACCEPTANCE[spec]) == numbers, spec


def test_acceptance_index_names_test_functions_or_a_live_check() -> None:
    manual = (ROOT / "docs/developer-manual.md").read_text(encoding="utf-8")
    manual_review = set()
    for spec, entries in ACCEPTANCE.items():
        for number, targets in entries.items():
            case = spec, number
            if not targets:
                manual_review.add(case)
                assert LIVE_CHECKS[case] in manual, case
            for target in targets:
                module, function = target.split(":", 1)
                assert f"test_{function}" in _test_functions(module), (case, target)
    assert manual_review == LIVE_CHECKS.keys()


def config_reference_rows() -> Iterator[str]:
    for setting in tune.SETTINGS:
        default = f"`{setting.default}`" if setting.default else "Empty"
        file = "`config.local.properties`" if setting.local else "`config.properties`"
        values = setting.values.replace("<", "&lt;")
        description = setting.description.replace("<", "&lt;")
        yield f"| {setting.section} | `{setting.key}` | {values} | {default} | {file} | {description} |"


def test_config_reference_matches_settings() -> None:
    manual = (ROOT / "docs/user-manual.md").read_text(encoding="utf-8")
    _, begin, after = manual.partition("<!-- BEGIN CONFIG REFERENCE -->")
    table, end, _ = after.partition("<!-- END CONFIG REFERENCE -->")
    assert begin and end
    heading, divider, *rows = table.strip().splitlines()
    assert heading == "| Section | Key | Values | Default | Usual file | Effect |"
    assert divider == "|---|---|---|---|---|---|"
    assert rows == list(config_reference_rows())
