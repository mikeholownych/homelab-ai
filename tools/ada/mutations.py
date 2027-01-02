"""ADA extensions for the repository's critical mutation harness."""
import sys


def register(registry):
    cases = [
        ("01", 'validate_document("manifest", manifest)', 'pass', "verifier_boundary[schema]", "SCHEMA"),
        ("02", 'digest(canonical(lock)) == manifest["lock_sha256"]', 'True', "verifier_boundary[lock]", "LOCK"),
        ("03", 'approval["manifest_sha256"] == digest(canonical(manifest))', 'True', "verifier_boundary[approval]", "APPROVAL"),
        ("04", 'verify_signature(policy["approval_key"], canonical(approval), signature)', 'pass', "verifier_boundary[signature]", "SIGNATURE"),
        ("05", 'check(digest(data) == item["sha256"], "artifact digest")', 'pass', "verifier_boundary[digest]", "DIGEST"),
        ("06", 'check(len(data) == item["size"], "artifact size")', 'pass', "verifier_boundary[size]", "SIZE"),
        ("07", 'check(info["namespace"] + "." + info["name"] == name, "collection identity")', 'pass', "verifier_boundary[identity]", "IDENTITY"),
        ("08", 'check(set(deps) == set(a["dependencies"]), "dependency metadata mismatch")', 'pass', "verifier_boundary[transitive]", "TRANSITIVE"),
        ("09", 'check(Version(by_id[dep]["version"]) in SpecifierSet(spec), "dependency version")', 'pass', "verifier_boundary[version]", "VERSION"),
        ("10", 'check(a["source"] in policy["allowed_sources"], "unauthorized source")', 'pass', "verifier_boundary[source]", "SOURCE"),
        ("11", 'verify_signature(policy["publisher_keys"][key], data, a["publisher_signature"])', 'pass', "verifier_boundary[publisher]", "PUBLISHER"),
        ("12", 'check(digest(policy["publisher_keys"][key].encode()) == key, "publisher key fingerprint")', 'pass', "verifier_boundary[publisher-key]", "PUBLISHER_KEY"),
        ("13", 'check(a["sha256"] not in policy["revoked_artifacts"], "revoked artifact")', 'pass', "verifier_boundary[revoked]", "REVOKED"),
        ("14", 'check(approval["key_id"] == key_id and key_id not in policy["revoked_keys"], "revoked or wrong approval key")', 'check(approval["key_id"] == key_id, "revoked or wrong approval key")', "verifier_boundary[revoked-key]", "REVOKED_KEY"),
        ("15", '(time.time() if now is None else now) < approval["expires"]', 'True', "verifier_boundary[expiry]", "EXPIRY"),
        ("16", 'all(p not in ("", ".", "..") for p in parts)', 'all(p not in ("", ".") for p in parts)', "verifier_boundary[path]", "PATH"),
        ("17", 'check(not member.issym(), "unsafe archive symlink")', 'pass', "verifier_boundary[symlink]", "SYMLINK"),
        ("18", 'check(len(folded) < MAX_MEMBERS and path.casefold() not in folded, "archive duplicate or count")', 'check(path.casefold() not in folded, "archive duplicate or count")', "verifier_boundary[count]", "COUNT"),
        ("19", 'check(lib.seccomp_rule_add(context, 0x00050001, number, 0) == 0,', 'check(True or lib.seccomp_rule_add(context, 0x00050001, number, 0) == 0,', "network_namespace", "NETWORK"),
        ("20", '"ANSIBLE_COLLECTIONS_SCAN_SYS_PATH": "false",', '"ANSIBLE_COLLECTIONS_SCAN_SYS_PATH": "true",', "ambient_collection_shadow", "AMBIENT_SHADOW"),
        ("21", 'sandbox_installed([python, "-I", "-B", "-m", "pip", "--isolated", "check"], stage, venv)', 'rename_noreplace(stage, destination)\n        sandbox_installed([python, "-I", "-B", "-m", "pip", "--isolated", "check"], stage, venv)', "install_boundary[partial]", "PARTIAL_PUBLICATION"),
        ("22", 'data = artifact_bytes(source, item)', 'data = bounded_read(source, item["size"])', "cas_integrity", "CAS_DIGEST"),
        ("23", 'artifact_bytes(target, item)', 'pass', "existing_cas_cannot_be_replaced", "CAS_REPLACEMENT"),
        ("24", 'check(normalized.get(a["name"]) == a["version"], "installed wheel mismatch")', 'pass', "installed_wheel_version", "INSTALLED"),
        ("25", 'check(not git("status", "--porcelain", "--untracked-files=normal"), "dirty source")', 'pass', "dirty_revision", "SOURCE_REVISION"),
        ("26", 'check(evidence["manifest_sha256"] == digest(canonical(manifest))', 'check(True', "evidence_binding", "EVIDENCE_BINDING"),
        ("27", 'identity = verify_bundle(stage, manifest, policy, approval, signature, policy_pin)', 'identity = digest(canonical(manifest))', "restore_revoked", "RESTORE_REVOKED"),
        ("28", 'venv = stage / venv_dir', 'venv = stage / "venv"', "install_boundary[venv]", "VENV"),
        ("29", 'check(any(a["id"] == "wheel:ansible-core" for a in artifacts), "missing ansible-core")', 'pass', "install_boundary[missing-core]", "MISSING_CORE"),
        ("30", 'check(expected <= actual, "missing artifact")', 'if not expected <= actual:\n        return {}', "verifier_boundary[missing]", "MISSING"),
        ("31", 'check(not member.islnk(), "unsafe archive hardlink")', 'pass', "verifier_boundary[hardlink]", "HARDLINK"),
        ("32", 'item is not None and item["direct"] and item["version"] == collection["version"]', 'True', "project_closure", "PROJECT_CLOSURE"),
        ("33", 'check(bounded_read(path, MAX_EXTRACTED) == expected, "installed wheel contents")', 'pass', "installed_wheel_tamper", "WHEEL_CONTENTS"),
        ("35", 'item is not None and item["version"] == pins[0].version', 'True', "project_wheel_closure", "PROJECT_WHEEL"),
        ("36", '(name.lower() not in CORE_SCRIPTS or item["name"] == "ansible-core")', 'True', "wheel_entrypoint_authority", "ENTRYPOINT_AUTHORITY"),
        ("37", 'check(module[0] == owner, "foreign import namespace")', 'pass', "import_ownership", "IMPORT_OWNER"),
        ("38", 'check(top not in {"pip", "setuptools", "pkg_resources", "_distutils_hack"},', 'check(True,', "bootstrap_namespace", "BOOTSTRAP_NAMESPACE"),
        ("39", 'check(set(actual) <= set(bootstrap) | allowed, "unexpected installed file")', 'pass', "unexpected_installed_file", "EXTRA_INSTALLED"),
        ("40", 'check(previous[0] == item["id"], "cross-owner import identity")', 'pass', "compiled_import_collision", "IMPORT_IDENTITY"),
        ("41", 'return sandbox(command, stage, env=env, readonly=(venv,))', 'return sandbox(command, stage, env=env)', "installed_environment_readonly", "VENV_READONLY"),
        ("42", '"/etc/group", str(runtime_prefix))', '"/etc/group")', "runtime_prefix_available", "RUNTIME_PREFIX"),
        ("43", 'stdin=subprocess.DEVNULL, pass_fds=(fd,)', 'stdin=None, pass_fds=(fd,)', "stdin_isolation", "STDIN_ISOLATION"),
        ("98", 'check(empty_gui, "unsupported GUI scripts")', 'pass', "gui_execution", "GUI_EXECUTION"),
        ("99", 'check(canonical, "ambiguous entry point group")', 'pass', "gui_group_alias", "GUI_GROUP_ALIAS"),
        ("100", 'parser.read_file(lines)', 'parser.read_string(text)', "gui_line_boundary", "GUI_LINE_BOUNDARY"),
    ]
    for number, old, new, node, invariant in cases:
        identity = "ADA-M" + number
        target = "tools/ada/assurance.py"
        if number in ("17", "31"):
            # Both explicit link checks and the generic member-type check enforce
            # this boundary. Weaken both checks for the intended link type.
            old = ('check(not member.issym(), "unsafe archive symlink")\n'
                   '                check(not member.islnk(), "unsafe archive hardlink")\n'
                   '                check((member.isfile() or member.isdir())')
            kind = "issym" if number == "17" else "islnk"
            new = old.replace('check(not member.' + kind + '(),', 'check(True,')
            new = new.replace('(member.isfile() or member.isdir())',
                              '(member.isfile() or member.isdir() or member.' + kind + '())')
        registry[identity] = {
            "description": "ADA enforcement " + invariant,
            "target_file": target,
            "mutation_type": "replace_exact",
            "mutation_value": {"old": old, "new": new},
            "test_command": [sys.executable, "-m", "pytest",
                             "tests/unit/test_ada_boundaries.py::test_" + node, "-q", "--tb=short"],
            "invariant_marker": "ADA_" + invariant,
            "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
            "expected_exit_code": 1,
        }

    closure = [
        ("44", "tools/ada/assurance.py", 'check(depth <= MAX_JSON_DEPTH, "JSON nesting")',
         'check(True, "JSON nesting")', "test_json_depth[65]", "ADA_JSON_DEPTH"),
        ("45", "tools/ada/assurance.py", 'check(previous[1] == package, "module package collision")',
         'if previous[1] != package: continue', "test_import_collisions[package]", "ADA_IMPORT_PACKAGE"),
        ("46", "tools/ada/assurance.py",
         'sandbox([launcher, "--version"], stage, aliases=((venv, final_venv),))',
         'pass', "test_launcher_validation_failure", "ADA_LAUNCHER_VALIDATION"),
        ("47", "tools/ada/assurance.py",
         'venv.is_absolute() and not any(', 'True or not any(',
         "test_launcher_unsafe_path_invariant", "ADA_LAUNCHER_PATH"),
        ("48", "tests/integration/baseline_container_harness.py",
         'if guard.returncode:\n        return guard.returncode',
         'if guard.returncode:\n        return 0', "test_contained_harness", "ADA_HARNESS_CONTAINMENT"),
        ("49", "tests/integration/Dockerfile.baseline",
         'RUN --network=none python3 /tmp/incident_guard.py',
         'RUN true', "test_contained_dockerfile[baseline]", "ADA_DOCKER_CONTAINMENT"),
        ("50", "tests/integration/Dockerfile.resolute",
         'RUN --network=none python3 /tmp/incident_guard.py',
         'RUN true', "test_contained_dockerfile[resolute]", "ADA_DOCKER_CONTAINMENT"),
        ("51", "scripts/assurance_case.py",
         'if not isinstance(manifest, dict) or not isinstance(manifest.get("signature"), dict):',
         'if False:', "test_manifest_shape_invariant", "REVIEW_MANIFEST_SHAPE"),
        ("52", "scripts/assurance_case.py",
         'if current.get("previous_record_digest") != previous:',
         'if False:', "test_predecessor_binding_invariant", "REVIEW_PREDECESSOR"),
        ("53", "scripts/assurance_case.py",
         'if sha256_file(path) != entry["sha256"]:\n                raise AssuranceError("predecessor archive digest mismatch")',
         'if False:\n                raise AssuranceError("predecessor archive digest mismatch")', "test_archive_integrity_invariant", "REVIEW_ARCHIVE_HASH"),
        ("54", "tools/ada/assurance.py",
         r'files[path].startswith(b"\x7fELF")',
         'True', "test_bundled_library_integrity_invariant", "REVIEW_NATIVE_INTEGRITY"),
    ]
    for number, target, old, new, node, invariant in closure:
        registry["ADA-M" + number] = {
            "description": "ADA closure " + invariant,
            "target_file": target, "mutation_type": "replace_exact",
            "mutation_value": {"old": old, "new": new},
            "test_command": [sys.executable, "-m", "pytest",
                             ("tests/unit/test_ada_review_closure.py::" if number in ("47", "51", "52", "53", "54")
                              else "tests/unit/test_ada_closure.py::") + node, "-q", "--tb=short"],
            "invariant_marker": invariant,
            "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
            "expected_exit_code": 1,
        }

    registry["ADA-M34"] = {
        "description": "ADA incident guard blocks acquisition",
        "target_file": "tools/ada/incident_guard.py", "mutation_type": "replace_exact",
        "mutation_value": {"old": "return 1", "new": "return 0"},
        "test_command": [sys.executable, "-m", "pytest",
                         "tests/unit/test_ada_boundaries.py::test_incident_guard", "-q", "--tb=short"],
        "invariant_marker": "ADA_INCIDENT_GUARD",
        "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    }

    for number, target, old, new, node, invariant in [
        ("55", "tools/ada/assurance.py", "            relocate_activation(script, final_venv)",
         "            pass", "test_relocated_activation_preserves_space_path", "ADA_ACTIVATION_PATH"),
        ("56", "tools/ada/mutations.py", 'if number in ("47", "51", "52", "53", "54")\n                              else',
         'if False\n                              else', "test_mutation_selectors_exist_in_declared_modules", "ADA_MUTATION_SELECTOR"),
    ]:
        registry["ADA-M" + number] = {
            "description": invariant, "target_file": target,
            "mutation_type": "replace_exact", "mutation_value": {"old": old, "new": new},
            "test_command": [sys.executable, "-m", "pytest",
                             "tests/unit/test_ada_review_closure.py::" + node, "-q", "--tb=short"],
            "invariant_marker": invariant,
            "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
            "expected_exit_code": 1,
        }

    registry["ADA-M57"] = {
        "description": "Accept Python 3.12 activation assignment",
        "target_file": "tools/ada/assurance.py", "mutation_type": "replace_exact",
        "mutation_value": {"old": "(?:export )?VIRTUAL_ENV=", "new": "export VIRTUAL_ENV="},
        "test_command": [sys.executable, "-m", "pytest",
                         "tests/unit/test_ada_review_closure.py::test_python312_activation_assignment",
                         "-q", "--tb=short"],
        "invariant_marker": "ADA_PY312_ACTIVATION",
        "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    }

    registry["ADA-M58"] = {
        "description": "Reject malformed predecessor path types",
        "target_file": "scripts/assurance_case.py", "mutation_type": "replace_exact",
        "mutation_value": {"old": 'if not isinstance(entry["path"], str):', "new": "if False:"},
        "test_command": [sys.executable, "-m", "pytest",
                         "tests/unit/test_ada_review_closure.py::test_predecessor_path_shape_invariant",
                         "-q", "--tb=short"],
        "invariant_marker": "REVIEW_PREDECESSOR_PATH",
        "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    }


    for number, old, new, node, marker in [
        ("59", "    write_pin(pin, (revision + \"\\n\").encode())",
         "    pass  # mutated pin write", "test_pin_write_failure_prevents_publication",
         "RECONCILE_PIN_BEFORE_PUBLICATION"),
        ("60", "            write_pin(pin, previous)",
         "            pass  # mutated rollback", "test_publication_failure_restores_approved_pin",
         "RECONCILE_PIN_ROLLBACK"),
    ]:
        registry["ADA-M" + number] = {
            "description": marker, "target_file": "roles/reconcile_controller/files/prepare_snapshot.py",
            "mutation_type": "replace_exact", "mutation_value": {"old": old, "new": new},
            "test_command": [sys.executable, "-m", "pytest", "tests/test_reconcile_snapshot_pin.py::" + node,
                             "-q", "--tb=short"],
            "invariant_marker": marker, "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
            "expected_exit_code": 1,
        }

    for number, old, new, node, marker in [
        ("61", "publish_with_pin(active, release, pin, revision)", "publish(active, release)",
         "test_prepare_publishes_with_pin_invariant", "RECONCILE_PREPARE_WIRING"),
        ("62", 'logging.exception("Failed to restore approved pin after publication failure")', "pass",
         "test_restore_failure_preserves_publication_error_invariant", "RECONCILE_RESTORE_DIAGNOSTIC"),
    ]:
        registry["ADA-M" + number] = {
            "description": marker, "target_file": "roles/reconcile_controller/files/prepare_snapshot.py",
            "mutation_type": "replace_exact", "mutation_value": {"old": old, "new": new},
            "test_command": [sys.executable, "-m", "pytest", "tests/test_reconcile_snapshot_pin.py::" + node,
                             "-q", "--tb=short"],
            "invariant_marker": marker,
            "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
            "expected_exit_code": 1,
        }

    for number, old, new, node, marker in [
        ("63", "                    if repaired:\n                        write_pin(pin, expected)",
         "                    if False:\n                        write_pin(pin, expected)", "test_existing_snapshot_repairs_pin_invariant", "RECONCILE_PIN_REPAIR"),
        ("64", 'if len(arguments) != 6:\n        raise SystemExit("An explicit pin path is required")',
         'if len(arguments) == 5:\n        source, revision, destination, cargo, hosts = arguments\n        pin = str(Path(destination).absolute().parent / "approved-snapshot-ref")\n    else:\n        source, revision, destination, cargo, pin, hosts = arguments',
         "test_explicit_pin_argument_invariant", "RECONCILE_EXPLICIT_PIN"),
        ("65", "        publish(active, release)\n    except BaseException:",
         "        publish(active, release)\n    except Exception:",
         "test_interrupt_preserves_matching_pin_invariant", "RECONCILE_INTERRUPT_PIN"),
        ("66", "        if active.resolve() == release.resolve():\n            raise",
         "        if False:\n            raise", "test_interrupt_preserves_matching_pin_invariant",
         "RECONCILE_INTERRUPT_PIN"),
    ]:
        registry["ADA-M" + number] = {
            "description": marker, "target_file": "roles/reconcile_controller/files/prepare_snapshot.py",
            "mutation_type": "replace_exact", "mutation_value": {"old": old, "new": new},
            "test_command": [sys.executable, "-m", "pytest", "tests/test_reconcile_snapshot_pin.py::" + node,
                             "-q", "--tb=short"],
            "invariant_marker": marker,
            "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
            "expected_exit_code": 1,
        }

    registry["ADA-M67"] = {
        "description": "RECONCILE_INTERRUPTED_PIN_WRITE",
        "target_file": "roles/reconcile_controller/files/prepare_snapshot.py",
        "mutation_type": "replace_exact",
        "mutation_value": {'old': '    try:\n        write_pin(pin, (revision + "\\n").encode())\n        publish(active, release)', 'new': '    write_pin(pin, (revision + "\\n").encode())\n    try:\n        publish(active, release)'},
        "test_command": [sys.executable, "-m", "pytest", "tests/test_reconcile_snapshot_pin.py::test_interrupted_pin_write_restores_previous_invariant", "-q", "--tb=short"],
        "invariant_marker": "RECONCILE_INTERRUPTED_PIN_WRITE",
        "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    }

    for number, old, new, node, marker in [
        ("68", "        fcntl.flock(lock, fcntl.LOCK_EX)", "        pass  # mutated shared lock",
         "test_shared_pin_publication_serializes_rollback_invariant", "RECONCILE_SHARED_PIN_SERIALIZATION"),
        ("69", "                with shared_pin_lock(pin):", "                if True:",
         "test_existing_snapshot_repair_holds_shared_lock_invariant", "RECONCILE_REPAIR_PIN_LOCK"),
    ]:
        registry["ADA-M" + number] = {
            "description": marker, "target_file": "roles/reconcile_controller/files/prepare_snapshot.py",
            "mutation_type": "replace_exact", "mutation_value": {"old": old, "new": new},
            "test_command": [sys.executable, "-m", "pytest", "tests/test_reconcile_snapshot_pin.py::" + node,
                             "-q", "--tb=short"],
            "invariant_marker": marker, "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
            "expected_exit_code": 1,
        }

    for number, old in [
        ("70", "            sync_directory(pin.parent)"),
        ("71", "    sync_directory(active.parent)"),
    ]:
        registry["ADA-M" + number] = {
            "description": "RECONCILE_PUBLICATION_DIRECTORY_SYNC",
            "target_file": "roles/reconcile_controller/files/prepare_snapshot.py",
            "mutation_type": "replace_exact",
            "mutation_value": {"old": old, "new": old[:len(old) - len(old.lstrip())] + "pass  # directory sync disabled"},
            "test_command": [sys.executable, "-m", "pytest",
                "tests/test_reconcile_snapshot_pin.py::test_publication_syncs_parent_directories_invariant", "-q", "--tb=short"],
            "invariant_marker": "RECONCILE_PUBLICATION_DIRECTORY_SYNC",
            "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
        }


    for number, parents in [
        ("72", "(current.parent, pin.parent)"),
        ("73", "(active.parent, pin.parent)"),
        ("74", "(active.parent, current.parent)"),
    ]:
        registry["ADA-M" + number] = {
            "description": "RECONCILE_RETRY_DIRECTORY_SYNC",
            "target_file": "roles/reconcile_controller/files/prepare_snapshot.py",
            "mutation_type": "replace_exact",
            "mutation_value": {
                "old": "(active.parent, current.parent, pin.parent)",
                "new": parents,
            },
            "test_command": [sys.executable, "-m", "pytest",
                "tests/test_reconcile_snapshot_pin.py::test_existing_snapshot_retry_completes_directory_sync_invariant",
                "-q", "--tb=short"],
            "invariant_marker": "RECONCILE_RETRY_DIRECTORY_SYNC",
            "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
            "expected_exit_code": 1,
        }

    registry["ADA-M75"] = {
        "description": "RECONCILE_LEGACY_DIRECTORY_SYNC",
        "target_file": "roles/reconcile_controller/files/prepare_snapshot.py",
        "mutation_type": "replace_exact",
        "mutation_value": {
            "old": "    if release.parent != active.parent:\n        sync_directory(release.parent)",
            "new": "    if False:\n        sync_directory(release.parent)",
        },
        "test_command": [sys.executable, "-m", "pytest",
            "tests/test_reconcile_snapshot_pin.py::test_legacy_directory_publication_syncs_both_parents_invariant",
            "-q", "--tb=short"],
        "invariant_marker": "RECONCILE_LEGACY_DIRECTORY_SYNC",
        "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    }

    for number, marker, old, new in [
        (76, "RECONCILE_SYMLINK_PARENT_PUBLICATION", "if active.resolve() == release.resolve():", "if active.resolve() == release:"),
        (77, "RECONCILE_SYMLINK_PARENT_PUBLICATION", "if active.resolve() != release.resolve():", "if active.resolve() != release:"),
    ]:
        registry[f"ADA-M{number}"] = {
            "description": marker,
            "target_file": "roles/reconcile_controller/files/prepare_snapshot.py",
            "mutation_type": "replace_exact",
            "mutation_value": {"old": old, "new": new},
            "test_command": [sys.executable, "-m", "pytest",
                "tests/test_reconcile_snapshot_pin.py::test_symlink_parent_publication_failure_preserves_active_release_invariant",
                "-q", "--tb=short"],
            "invariant_marker": marker,
            "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
            "expected_exit_code": 1,
        }

    for number, (case, old, new) in enumerate([
        ("ROOT", "digest(root) == root_sha256", "True"),
        ("DIGEST", "digest(wheel) == sha256", "True"),
        ("PUBLISHER", 'publisher["workflow"]', "workflow"),
        ("PROOF", 'bool(entry.get("inclusionProof"))', "True"),
        ("IDENTITY", 'cert["issuer"] == ISSUER', "True"),
        ("LOG", 'any(t["type"] == "Tlog" for t in verified["verifiedTimestamps"])', "True"),
        ("PREDICATE", 'statement["predicateType"] == PREDICATE', "True"),
        ("SUBJECT", 'statement["subject"] == [{"name": filename, "digest": {"sha256": sha256}}]', "True"),
        ("SIGNATURE", "timeout=20, check=True", "timeout=20, check=False"),
        ("OUTER", "type(version) is int and version == 1", "True"),
        ("BOOLEAN", "type(version) is int and version == 1", "version == 1"),
        ("SAN", 'cert["subjectAlternativeName"] == identity', "True"),
        ("EXECUTABLE", '"/usr/bin/gh"', '"gh"'),
        ("ENVIRONMENT", "env={", "env=None and {"),
    ], start=78):
        marker = "ADA_PUBLISH_" + case
        registry[f"ADA-M{number}"] = {
            "description": marker,
            "target_file": "tools/ada/publisher.py",
            "mutation_type": "replace_exact",
            "mutation_value": {"old": old, "new": new},
            "test_command": [sys.executable, "-m", "pytest",
                f"tests/unit/test_ada_publisher.py::test_attestation_boundary[{case}]",
                "-q", "--tb=short"],
            "invariant_marker": marker,
            "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
            "expected_exit_code": 1,
        }

    for number, (case, old) in enumerate([
        ("ABI", "suffix == EXTENSION_SUFFIXES[0]"),
        ("ELF", 'payload.startswith(b"\\x7fELF")'),
        ("OWNER", "len(name) == 1 and MYPYC_HELPER.fullmatch(name[0])"),
        ("NAME", "MYPYC_HELPER.fullmatch(stem)"),
        ("NESTED", "helper = (len(parts) == 1"),
    ], start=92):
        marker = "ADA_MYPYC_" + case
        registry[f"ADA-M{number}"] = {
            "description": marker,
            "target_file": "tools/ada/assurance.py",
            "mutation_type": "replace_exact",
            "mutation_value": {"old": old, "new": {"OWNER": "False", "NESTED": "helper = (True"}.get(case, "True")},
            "test_command": [sys.executable, "-m", "pytest",
                f"tests/unit/test_ada_review_closure.py::test_mypyc_identity[{case}]",
                "-q", "--tb=short"],
            "invariant_marker": marker,
            "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
            "expected_exit_code": 1,
        }

    registry["ADA-M97"] = {
        "description": "ADA_SIDECAR_PYTHON",
        "target_file": "tools/ada/assurance.py",
        "mutation_type": "replace_exact",
        "mutation_value": {"old": "module[1] or sidecar", "new": "True"},
        "test_command": [sys.executable, "-m", "pytest",
            "tests/unit/test_ada_review_closure.py::test_module_sidecar[python]",
            "-q", "--tb=short"],
        "invariant_marker": "ADA_SIDECAR_PYTHON",
        "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    }

    for number, marker, old, new, test in [
        (116, "CI_MOUNT", "for flag in ro nosuid nodev", "for flag in nosuid nodev", "mount"),
        (115, "CI_READONLY", "stat.S_IMODE(mode) & ~0o222", "stat.S_IMODE(mode)", "install_generation"),
        (101, "CI_DIGEST", "ada.digest(data) == pin", "True", "transport"),
        (102, "CI_PATH", "name in DOCUMENTS or", "True or", "transport"),
        (103, "CI_IMAGE", "assurance.verify_approval(*envelope, pin)", "pass", "container_approval"),
        (104, "CI_SEARCH", 'os.environ.get("ANSIBLE_COLLECTIONS_SCAN_SYS_PATH") == "false"',
         "True", "install_generation"),
        (105, "CI_SEAL", "seal(generation) == expected", "True", "install_generation"),
        (106, "CI_FAST_LOCK", 'ada.verify_pins(artifacts, workspace, ("requirements-gateway-test.lock", "requirements-quality.lock"))',
         "pass", "fast_lock"),
        (107, "CI_RECHECK", "manifest, _ = verify_ci(bundle, policy_pin, workspace)",
         "manifest = envelope(bundle)[0]", "install_generation"),
        (108, "CI_SCOPE", 'check(manifest["lock"]["resolver"] != CI_RESOLVER, "CI-only approval")',
         "pass", "fast_lock"),
        (109, "CI_HOST_SCOPE", 'ada.check(manifest["lock"]["resolver"] == ada.CI_RESOLVER, "not CI approval")',
         "pass", "other_profile"),
        (110, "CI_IMAGE_SCOPE", 'assurance.check(envelope[0]["lock"]["resolver"] == assurance.CI_RESOLVER, "not CI approval")',
         "pass", "other_profile"),
        (112, "CI_NOBLE_MOUNT", "dst=/ada-controller,readonly", "dst=/ada-controller", "noble_controller"),
        (113, "CI_NOBLE_CORE", '"/ada-controller/bin/python"', '"/usr/bin/python3"', "noble_controller"),
        (111, "CI_RUNTIME", "all(version in supported for version in versions)", "True", "runtime"),
    ]:
        registry[f"ADA-M{number}"] = {
            "description": marker,
            "target_file": ".github/actions/ada-controller/action.yml" if number == 116 else (
                "tools/ada/incident_guard.py" if number in (103, 110) else (
                "tests/integration/baseline_container_harness.py" if number in (112, 113) else
                "tools/ada/assurance.py" if number == 108 else "tools/ada/ci.py")),
            "mutation_type": "replace_exact", "mutation_value": {"old": old, "new": new},
            "test_command": [sys.executable, "-m", "pytest",
                             f"tests/unit/test_ada_ci.py::test_{test}", "-q", "--tb=short"],
            "invariant_marker": marker,
            "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
            "expected_exit_code": 1,
        }

    registry["ADA-M114"] = {
        "description": "CI_WRAPPER_CACHE",
        "target_file": "scripts/run-ansible-snapshot",
        "mutation_type": "replace_exact",
        "mutation_value": {
            "old": 'python3 -I -B "$SCRIPT_DIR/finalize-evidence.py"',
            "new": 'python3 -I "$SCRIPT_DIR/finalize-evidence.py"',
        },
        "test_command": [sys.executable, "-m", "pytest",
                         "tests/test_run_wrapper.py::RunWrapperTests::test_wrapper_preserves_sealed_python_cache",
                         "-q", "--tb=short"],
        "invariant_marker": "CI_WRAPPER_CACHE",
        "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    }
