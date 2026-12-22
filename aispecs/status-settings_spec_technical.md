# Optional agent settings in kankan status (not implemented)

Implements [status-settings F§§1–3](status-settings_spec_functional.md) and extends [operations T§9.1](workflowops_spec_technical.md#91-kankan-status) and [status-format T§§1–2](status-format_spec_technical.md#1-data-diagstatus).

## 1. Status data

In [diag.status](../kankan/diag.py), add `settings.teamreview` and `settings.partners`, each a list of strings or None. Reuse the loaded adapters and settings_state. On adapter load failure return None for both and retain adapter_error. Otherwise build [boardsettings.specs](../kankan/boardsettings.py) once for the new calculation and iterate [boardconfig.OPTIONAL_KEYS](../kankan/boardconfig.py).

Treat missing saved lists as empty. For a present list, reject malformed containers, entries filtered out by saved_optional and duplicate harnesses as unavailable for that key. For each key, check for harnesses outside the loaded adapters. Build a map keyed by harness from boardsettings.saved_optional, then overlay the stored value map for that key from settings_state.settings, including explicit None entries. If any absent harness has a nonempty choice in that map, return None for this key alone. Otherwise take the nonempty values of boardconfig.in_force in loaded adapter order. Validate each name against its harness with the same type parser as agents_up.validate. If a name fails validation or belongs to another harness, return None for that key alone. Avoid optional_types here because it silently drops individual parse failures. Catch KankanError from model_catalog.parse_type locally. Existing settings_setup merges preserve absent harness choices even after an explicit clear, so continue reporting unavailable until that selection is resolved. Keep settings.effective and the existing diagnostics intact. No additional board requests or configuration writes.

## 2. Rendering

In diag.status_text, immediately after the phase loop, iterate the same keys. Use [messages](../kankan/messages.py) templates for the assignment with comma-joined names and for the unavailable case. Test explicitly for None before joining. Leave status_v1 and the phase formatter alone.

## 3. Verification

Extend [test_status.py](../tests/test_status.py) with seeded status cases for [status-settings F§3](status-settings_spec_functional.md#3-acceptance). Parse the complete assignment lines together with agents_up.parse_wanted and validate them with the fixture adapters. Assert explicit empty lists survive parsing. Check both JSON fields through the CLI and cover a bad selection beside a healthy list.

Cover reversed seed order, pending edits, an integration phase with instance, waiting and dependency rows before both assignments in normal and verbose output, unbound status, migration output, malformed saved data and total adapter failure. Test missing harnesses with a saved choice alone, a stored selection alone and a stored None overriding a seed. Test the retained absent choice after clearing while its harness is missing.

In [test_up.py](../tests/test_up.py), use run_up with the existing fake start and wait. Capture assignments, change the settings, replay each line separately and compare effective choices after reopening the project. Check both saved lists and verify a copied type accepts an active cost refusal only on replay. Verify the untouched list stays unchanged and replay an empty assignment over a populated list.
