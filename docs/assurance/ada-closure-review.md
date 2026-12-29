# ADA-1 closure dispositions

All findings apply to PR #69 at 89e4cbc3695726dae8f8e848e0b23329a08987c4.
Independent final-head review remains outstanding.

| Finding | Root cause and enforcement | Regression and mutation | Disposition |
|---|---|---|---|
| ADA-CR01, 5080826999 | Direct documentation, harness and image builds bypassed the bootstrap guard. Guard the harness before Docker and both image builds with network disabled. | test_contained_harness, test_contained_dockerfile, test_incident_guard; ADA-M34, M48–M50 | Offline regression pending exact composite mutation qualification |
| ADA-CR02, 5080826998 | Rewritten shebangs could contain spaces. Reject unsupported whitespace and long paths before publication, then invoke the installed Galaxy launcher at the final path in the network-denied sandbox. | test_launcher_path, test_launcher_validation_failure, test_full_offline_install_and_atomic_failure; ADA-M46–M47 | Synthetic installation checked, final composite qualification pending |
| ADA-CR03, 5080826993 | Import identity check rejected same-owner Python and extension alternatives. Enforce owner, kind, supported suffix and namespace checks in verify_module_names. | test_python_extension_fallback, test_import_collisions, test_compiled_import_collision; ADA-M40, M45 | Offline regression checked, independent review pending |
| ADA-CR04, review 6538792161 | Decoder recursion escaped CLI error handling. Bound nesting before decoding and normalize parser failures in decode. | test_json_depth, test_nested_cli, test_bad_json; ADA-M44 | Offline regression checked, independent review pending |

The acquisition inventory includes Make bootstrap, quality CI, README,
historical operator fixture documentation, direct container harness invocation,
both Dockerfiles and the offline installer. No repository guard controls a
manually invoked global Galaxy binary. The offline installer requires an
independently approved bundle and a network-denied sandbox. Its approval and
publisher trust must be initialized separately by the owner. Existing caches
remain unapproved. Hosted quality that needs unavailable collections remains
blocked. The upstream incident remains BLOCKED_UPSTREAM_SECURITY_INCIDENT.
