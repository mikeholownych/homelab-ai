from __future__ import annotations

import ast
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml


REPO_ROOT = Path(__file__).resolve().parents[1]

PRODUCTION_SCAN_ROOTS = (
    ".github",
    "group_vars",
    "host_vars",
    "inventory",
    "playbooks",
    "roles",
    "scripts",
)

PRODUCTION_ROOTS = (
    ".github",
    "group_vars",
    "host_vars",
    "inventory",
    "playbooks",
    "roles",
    "scripts",
)

PRODUCTION_FILES = (
    ".ansible-lint",
    ".yamllint",
    "Makefile",
    "ansible.cfg",
    "requirements.txt",
    "requirements.yml",
)

# Extra roots scanned ONLY for hardcoded credentials (the other banned-content rules
# stay scoped to PRODUCTION_SCAN_ROOTS).
CREDENTIAL_SCAN_ROOTS = (
    "tasks",
    "filter_plugins",
    "orchestrator_gateway",
    "orchestrator_runtime",
    "orchestrator_contract",
    "tools",
    "observability",
)
CREDENTIAL_SCAN_SUFFIXES = {".py", ".yaml", ".yml", ".j2", ".env", ".service"}
# "token" must not match LLM vocabulary (tokens, tokenize, tokenizer).
CREDENTIAL_NAME_PATTERN = re.compile(r"(password|passwd|secret|token(?!s|ize|izer)|api_?key)", re.IGNORECASE)
# Names ending like this hold a reference to a secret (file, Vault path or field), not the secret.
CREDENTIAL_REFERENCE_NAME_SUFFIX = re.compile(
    r"(_path|_paths|_file|_files|_filename|_file_key|_dir|_id|_ids|_type|_ref|_ttl|_sha256|_seconds|_limit|_keys|_field|_name)$",
    re.IGNORECASE,
)
YAML_CREDENTIAL_LINE_PATTERN = re.compile(
    r"^\s*(?:-\s*)?(?P<key>[A-Za-z0-9_.\-]+)\s*:\s*(?P<value>\S.*?)\s*$"
)
# Known fake fixtures that are safe to appear as literals (AWS docs example key, fake GitHub/OpenAI
# style strings used by the gateway egress tests). Keep this list tiny and exact.
CREDENTIAL_FIXTURE_ALLOWLIST = (
    "AKIAIOSFODNN7EXAMPLE",
    "ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789",
    "sk-ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789",
    # Obviously fake values used by the phase14 scheduler tests.
    "test-gateway-token-not-a-secret",
    "BAD_TOKEN",
)
EXCLUDED_RELATIVE_PATHS = (
    Path("docs"),
    Path("evidence"),
    Path("tests/fixtures"),
)
EXCLUDED_PATH_PARTS = {
    ".git",
    ".pytest_cache",
    ".venv",
    ".worktrees",
    "__pycache__",
    ".ansible",
}
TEXT_FILE_SUFFIXES = {
    ".cfg",
    ".conf",
    ".env",
    ".ini",
    ".j2",
    ".py",
    ".service",
    ".sh",
    ".txt",
    ".yaml",
    ".yml",
}
TEXT_FILENAMES = {"Makefile"}
REQUIREMENTS_PIN_PATTERN = re.compile(
    r"^pyyaml==(?P<version>\S+)\s*\\?$", re.IGNORECASE | re.MULTILINE
)
YAML_SUFFIXES = {".yaml", ".yml"}

RAW_BANNED_PATTERNS = {
    "ansible_vault_env_reference": re.compile(r"\$ANSIBLE_VAULT"),
}
PIPE_TO_SHELL_PATTERNS = {
    "curl_pipe_shell": re.compile(r"\bcurl\b[\s\S]*?\|\s*(?:bash|sh)\b", re.IGNORECASE),
    "wget_pipe_shell": re.compile(r"\bwget\b[\s\S]*?\|\s*(?:bash|sh)\b", re.IGNORECASE),
}
RAW_COMMAND_SEGMENT_PATTERNS = {
    "curl_pipe_shell": re.compile(
        r"(?:^|[;&(|=:,]\s*|\bthen\b\s*)(?:sudo\s+)?(?:[A-Za-z_][A-Za-z0-9_]*=\S+\s+)*curl\b[\s\S]*?\|\s*(?:bash|sh)\b",
        re.IGNORECASE,
    ),
    "wget_pipe_shell": re.compile(
        r"(?:^|[;&(|=:,]\s*|\bthen\b\s*)(?:sudo\s+)?(?:[A-Za-z_][A-Za-z0-9_]*=\S+\s+)*wget\b[\s\S]*?\|\s*(?:bash|sh)\b",
        re.IGNORECASE,
    ),
}
COMMAND_KEYS = {
    "shell",
    "ansible.builtin.shell",
    "command",
    "ansible.builtin.command",
    "raw",
    "ansible.builtin.raw",
}
ACTION_KEY = "action"
LOCAL_ACTION_KEY = "local_action"
ACTION_COMMAND_PATTERN = re.compile(
    r"^(?:ansible\.builtin\.)?(?:shell|command|raw)\b(?P<command>[\s\S]*)$",
    re.IGNORECASE,
)
ACTION_MODULE_NAME_PATTERN = re.compile(
    r"^(?:ansible\.builtin\.)?(?P<module>shell|command|raw)\b(?P<command>[\s\S]*)$",
    re.IGNORECASE,
)
LATEST_EXACT_KEYS = {"tag", "version", "state", "image", "container_image", "image_tag"}
LATEST_LIST_KEYS = {"images", "container_images"}
DOCKER_IMAGE_MODULE_KEYS = {"community.docker.docker_image", "docker_image"}
APPROLE_SECRET_ID_PATTERN = re.compile(
    r"""
    ^
    \s*
    (?:
        vault_approle_secret_id |
        approle_secret_id |
        secret_id
    )
    \s*:\s*
    (?P<value>.+?)
    \s*$
    """,
    re.IGNORECASE | re.MULTILINE | re.VERBOSE,
)
APPROLE_ALLOWED_TOKENS = {
    "example",
    "example-secret-id",
    "placeholder",
    "changeme",
    "!vault |",
}
APPROLE_ALLOWED_JINJA_EXPRESSION = re.compile(r"^\{\{\s*[^}]+\s*\}\}$")
PYTHON_EXECUTION_PATTERNS = (
    re.compile(
        r"subprocess\.(?:run|call|check_call|check_output|Popen)\s*\(\s*(?P<quote>['\"])(?P<command>.*?)(?P=quote).*?shell\s*=\s*True",
        re.IGNORECASE,
    ),
    re.compile(
        r"os\.system\s*\(\s*(?P<quote>['\"])(?P<command>.*?)(?P=quote)\s*\)",
        re.IGNORECASE,
    ),
)


def is_path_excluded(path: Path, repo_root: Path) -> bool:
    relative_path = path.relative_to(repo_root)

    if any(part in EXCLUDED_PATH_PARTS for part in relative_path.parts):
        return True
    return any(
        relative_path == excluded_path or excluded_path in relative_path.parents
        for excluded_path in EXCLUDED_RELATIVE_PATHS
    )


def is_probably_binary(data: bytes) -> bool:
    if b"\x00" in data:
        return True
    if not data:
        return False

    text_bytes = bytearray({7, 8, 9, 10, 12, 13, 27})
    text_bytes.extend(range(0x20, 0x7F))
    non_text = sum(byte not in text_bytes for byte in data)
    return (non_text / len(data)) > 0.30


def is_scannable_text_file(path: Path) -> bool:
    data = path.read_bytes()
    if is_probably_binary(data):
        return False
    try:
        data.decode("utf-8")
        return True
    except UnicodeDecodeError:
        return not is_probably_binary(data)


def read_scannable_text(path: Path) -> str | None:
    data = path.read_bytes()
    if is_probably_binary(data):
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("utf-8", errors="replace")


def iter_production_files() -> list[Path]:
    explicit_paths = [REPO_ROOT / relpath for relpath in PRODUCTION_FILES]
    rooted_paths: list[Path] = []

    for root_name in PRODUCTION_SCAN_ROOTS:
        root_path = REPO_ROOT / root_name
        if not root_path.exists():
            continue
        for path in root_path.rglob("*"):
            if path.is_file() and not is_path_excluded(path, REPO_ROOT) and is_scannable_text_file(path):
                rooted_paths.append(path)

    all_paths = explicit_paths + rooted_paths
    existing = [
        path
        for path in all_paths
        if path.exists()
        and path.is_file()
        and not is_path_excluded(path, REPO_ROOT)
        and (
            path in explicit_paths
            or path.name in TEXT_FILENAMES
            or path.suffix in TEXT_FILE_SUFFIXES
            or is_scannable_text_file(path)
        )
    ]
    return sorted(set(existing))


def iter_yaml_nodes(node: object):
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from iter_yaml_nodes(value)
    elif isinstance(node, list):
        for item in node:
            yield from iter_yaml_nodes(item)


def load_yaml_documents(content: str) -> list[object]:
    try:
        return list(yaml.safe_load_all(content))
    except yaml.YAMLError:
        return []


def is_latest_sensitive_key(key: str) -> bool:
    normalized_key = key.strip().lower()
    if normalized_key in LATEST_EXACT_KEYS:
        return True
    return normalized_key.endswith(("_image", "_tag", "_version"))


def value_has_mutable_latest(value: object) -> bool:
    if isinstance(value, str):
        normalized_value = value.strip().strip("'\"").lower()
        return normalized_value == "latest" or normalized_value.endswith(":latest")
    if isinstance(value, list):
        return any(value_has_mutable_latest(item) for item in value)
    return False


def contains_mutable_latest_violation(content: str) -> bool:
    for document in load_yaml_documents(content):
        for mapping in iter_yaml_nodes(document):
            for key, value in mapping.items():
                if not isinstance(key, str):
                    continue
                normalized_key = key.strip().lower()
                if normalized_key in DOCKER_IMAGE_MODULE_KEYS and isinstance(value, dict):
                    image_name = value.get("name")
                    if value_has_mutable_latest(image_name):
                        return True
                if not is_latest_sensitive_key(key):
                    if normalized_key in LATEST_LIST_KEYS and value_has_mutable_latest(value):
                        return True
                    continue
                if value_has_mutable_latest(value):
                    return True
    return False


def find_pipe_to_shell_violation(content: str, source_name: str) -> list[str]:
    violations: list[str] = []
    if Path(source_name).suffix in YAML_SUFFIXES:
        for document in load_yaml_documents(content):
            for mapping in iter_yaml_nodes(document):
                for command_text in extract_yaml_command_strings(mapping):
                    normalized_command = normalize_shell_command(command_text)
                    for label, pattern in PIPE_TO_SHELL_PATTERNS.items():
                        if pattern.search(normalized_command):
                            violations.append(label)
        return violations

    for candidate in iter_raw_command_candidates(content, source_name):
        for label, pattern in RAW_COMMAND_SEGMENT_PATTERNS.items():
            if pattern.search(candidate):
                violations.append(label)
    return violations


def extract_yaml_command_strings(mapping: dict[object, object]) -> list[str]:
    normalized_items = {
        key.strip().lower(): value
        for key, value in mapping.items()
        if isinstance(key, str)
    }
    commands: list[str] = []

    for module_key in COMMAND_KEYS:
        module_value = normalized_items.get(module_key)
        if isinstance(module_value, str):
            commands.append(module_value)
        elif isinstance(module_value, dict):
            commands.extend(extract_command_fields(module_value))

    for action_key in (ACTION_KEY, LOCAL_ACTION_KEY):
        action_value = normalized_items.get(action_key)
        if action_value is not None:
            commands.extend(resolve_action_commands(action_value, normalized_items))

    return commands


def resolve_action_commands(
    action_value: object, sibling_items: dict[str, object]
) -> list[str]:
    if isinstance(action_value, str):
        action_match = ACTION_COMMAND_PATTERN.match(action_value.strip())
        if action_match:
            inline_command = action_match.group("command").strip()
            if inline_command:
                return [inline_command]
            return extract_command_fields(sibling_items)
        return []

    if isinstance(action_value, dict):
        merged_mapping = dict(action_value)
        if "args" not in merged_mapping and isinstance(sibling_items.get("args"), dict):
            merged_mapping["args"] = sibling_items["args"]
        for candidate_key in ("cmd", "_raw_params", "free_form"):
            if candidate_key not in merged_mapping and isinstance(sibling_items.get(candidate_key), str):
                merged_mapping[candidate_key] = sibling_items[candidate_key]
        return extract_action_mapping_commands(merged_mapping)

    return []


def extract_action_mapping_commands(action_mapping: dict[object, object]) -> list[str]:
    normalized_items = {
        key.strip().lower(): value
        for key, value in action_mapping.items()
        if isinstance(key, str)
    }
    commands: list[str] = []

    module_value = normalized_items.get("module") or normalized_items.get("__ansible_module__")
    if isinstance(module_value, str):
        module_match = ACTION_MODULE_NAME_PATTERN.match(module_value.strip())
        if module_match:
            inline_command = module_match.group("command").strip()
            if inline_command:
                commands.append(inline_command)
            else:
                commands.extend(extract_command_fields(normalized_items))

    return commands


def extract_command_fields(mapping: dict[object, object]) -> list[str]:
    normalized_items = {
        key.strip().lower(): value
        for key, value in mapping.items()
        if isinstance(key, str)
    }
    commands: list[str] = []

    for candidate_key in ("cmd", "_raw_params", "free_form"):
        candidate_value = normalized_items.get(candidate_key)
        if isinstance(candidate_value, str):
            commands.append(candidate_value)

    args_value = normalized_items.get("args")
    if isinstance(args_value, dict):
        for candidate_key in ("cmd", "_raw_params", "free_form"):
            candidate_value = args_value.get(candidate_key)
            if isinstance(candidate_value, str):
                commands.append(candidate_value)

    return commands


def normalize_shell_command(command: str) -> str:
    normalized = re.sub(r"\\\s*\n\s*", " ", command)
    normalized = re.sub(r"\n\s*\|\s*", " | ", normalized)
    return normalized


def iter_raw_command_candidates(content: str, source_name: str):
    source_path = Path(source_name)
    sanitized_content = strip_jinja_comments(content) if source_path.suffix == ".j2" else content

    if source_path.name == "Makefile":
        yield from iter_makefile_candidates(sanitized_content)
        return

    if source_path.suffix == ".service":
        yield from iter_systemd_execstart_candidates(sanitized_content)
        return

    if source_path.suffix == ".py":
        yield from iter_python_command_candidates(sanitized_content)
        return

    lines = sanitized_content.splitlines()
    index = 0

    while index < len(lines):
        line = lines[index]
        stripped = line.strip()

        if not stripped or stripped.startswith("#") or stripped.startswith("{#"):
            index += 1
            continue

        if contains_raw_pipe_launcher(stripped):
            candidate, next_index = collect_raw_shell_command(lines, index)
            yield candidate
            index = next_index
            continue

        index += 1


def iter_makefile_candidates(content: str):
    lines = content.splitlines()
    index = 0

    while index < len(lines):
        if lines[index].startswith("\t"):
            candidate, next_index = collect_recipe_command(lines, index)
            if candidate is not None:
                yield candidate
            index = next_index
            continue
        index += 1


def iter_systemd_execstart_candidates(content: str):
    logical_lines: list[str] = []
    current_line = ""

    for raw_line in content.splitlines():
        line = raw_line.rstrip()
        if current_line:
            current_line = f"{current_line} {line.lstrip()}"
        else:
            current_line = line

        if current_line.endswith("\\"):
            current_line = current_line[:-1].rstrip()
            continue

        logical_lines.append(current_line)
        current_line = ""

    if current_line:
        logical_lines.append(current_line)

    for line in logical_lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.lower().startswith("execstart="):
            exec_value = stripped.split("=", 1)[1].strip()
            shell_match = re.search(
                r"(?:^|\s)(?:\S*/)?(?:sh|bash)\s+-[A-Za-z]*c[A-Za-z]*\s+(['\"])(?P<command>.*?)(\1)",
                exec_value,
            )
            if shell_match:
                yield normalize_shell_command(shell_match.group("command"))
            yield normalize_shell_command(exec_value)


def iter_python_command_candidates(content: str):
    try:
        module = ast.parse(content)
    except SyntaxError:
        return

    annotate_python_parents(module)
    alias_map = collect_python_import_aliases(module)
    constants_by_scope = collect_python_string_assignments(module)

    for node in ast.walk(module):
        if not isinstance(node, ast.Call):
            continue

        qualified_name = resolve_python_call_name(node.func, alias_map)
        if qualified_name == "os.system":
            command = extract_ast_string(
                node.args[0] if node.args else None,
                resolver=build_python_name_resolver(node, constants_by_scope),
            )
            if command:
                yield normalize_shell_command(command)
            continue

        if qualified_name in {
            "subprocess.run",
            "subprocess.call",
            "subprocess.check_call",
            "subprocess.check_output",
            "subprocess.Popen",
        } and has_shell_true(node):
            command_node = None
            if node.args:
                command_node = node.args[0]
            else:
                for keyword in node.keywords:
                    if keyword.arg in {"args", "cmd"}:
                        command_node = keyword.value
                        break
            command = extract_ast_string(
                command_node,
                resolver=build_python_name_resolver(node, constants_by_scope),
            )
            if command:
                yield normalize_shell_command(command)


def collect_python_import_aliases(module: ast.Module) -> dict[str, str]:
    alias_map: dict[str, str] = {}

    for node in ast.walk(module):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in {"subprocess", "os"}:
                    alias_map[alias.asname or alias.name] = alias.name
        elif isinstance(node, ast.ImportFrom) and node.module in {"subprocess", "os"}:
            for alias in node.names:
                local_name = alias.asname or alias.name
                alias_map[local_name] = f"{node.module}.{alias.name}"

    return alias_map


def annotate_python_parents(module: ast.Module) -> None:
    for parent in ast.walk(module):
        for child in ast.iter_child_nodes(parent):
            child.parent = parent


def collect_python_string_assignments(module: ast.Module) -> dict[ast.AST, list[tuple[int, str, ast.AST]]]:
    assignments_by_scope: dict[ast.AST, list[tuple[int, str, ast.AST]]] = {}

    for scope in ast.walk(module):
        if not isinstance(scope, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        scope_assignments: list[tuple[int, str, ast.AST]] = []
        for child in getattr(scope, "body", []):
            if isinstance(child, ast.Assign):
                for target in child.targets:
                    if isinstance(target, ast.Name):
                        scope_assignments.append((child.lineno, target.id, child.value))
            elif isinstance(child, ast.AnnAssign) and isinstance(child.target, ast.Name) and child.value is not None:
                scope_assignments.append((child.lineno, child.target.id, child.value))
        assignments_by_scope[scope] = scope_assignments

    return assignments_by_scope


def resolve_python_call_name(node: ast.AST, alias_map: dict[str, str]) -> str | None:
    if isinstance(node, ast.Name):
        return alias_map.get(node.id, node.id)
    if isinstance(node, ast.Attribute):
        base_name = resolve_python_call_name(node.value, alias_map)
        if base_name:
            return f"{base_name}.{node.attr}"
    return None


def has_shell_true(node: ast.Call) -> bool:
    for keyword in node.keywords:
        if keyword.arg == "shell" and isinstance(keyword.value, ast.Constant):
            return keyword.value.value is True
    return False


def build_python_name_resolver(
    node: ast.AST,
    constants_by_scope: dict[ast.AST, list[tuple[int, str, ast.AST]]],
):
    def resolver(name: str, seen: set[str]) -> str | None:
        for scope in iter_enclosing_python_scopes(node):
            for lineno, assigned_name, assigned_value in reversed(constants_by_scope.get(scope, [])):
                if assigned_name != name or lineno > getattr(node, "lineno", 0):
                    continue
                return extract_ast_string(assigned_value, resolver=resolver, seen=seen | {name})
        return None

    return resolver


def iter_enclosing_python_scopes(node: ast.AST):
    current: ast.AST | None = node
    scopes: list[ast.AST] = []

    while current is not None:
        if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Module)):
            scopes.append(current)
        current = getattr(current, "parent", None)

    return scopes


def extract_ast_string(
    node: ast.AST | None,
    *,
    resolver=None,
    seen: set[str] | None = None,
) -> str | None:
    seen = seen or set()
    if node is None:
        return None
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name) and resolver is not None and node.id not in seen:
        return resolver(node.id, seen)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left_value = extract_ast_string(node.left, resolver=resolver, seen=seen)
        right_value = extract_ast_string(node.right, resolver=resolver, seen=seen)
        if left_value is not None and right_value is not None:
            return left_value + right_value
    if isinstance(node, ast.JoinedStr):
        parts: list[str] = []
        for value in node.values:
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                parts.append(value.value)
            elif isinstance(value, ast.FormattedValue):
                parts.append("__expr__")
            else:
                return None
        return "".join(parts)
    return None


def strip_jinja_comments(content: str) -> str:
    return re.sub(r"{#.*?#}", "", content, flags=re.DOTALL)


def contains_raw_pipe_launcher(command: str) -> bool:
    normalized = command.strip()
    return bool(
        re.search(
            r"(?:^|[;&]|\bthen\b)\s*(?:sudo\s+)?(?:[A-Za-z_][A-Za-z0-9_]*=\S+\s+)*(?:curl|wget)\b",
            normalized,
            re.IGNORECASE,
        )
    )


def collect_recipe_command(lines: list[str], start_index: int) -> tuple[str | None, int]:
    line = lines[start_index].lstrip()
    command = line.lstrip("@").strip()
    index = start_index + 1

    while index < len(lines):
        next_line = lines[index]
        next_stripped = next_line.strip()
        if not next_line.startswith("\t"):
            break
        if command.endswith("\\") or next_stripped.startswith("|"):
            command = f"{command.rstrip('\\').rstrip()} {next_stripped.lstrip('@').strip()}"
            index += 1
            continue
        break

    if re.match(r"^(?:echo|printf)\b", command):
        return None, index
    return normalize_shell_command(command), index


def collect_raw_shell_command(lines: list[str], start_index: int) -> tuple[str, int]:
    command = lines[start_index].strip()
    index = start_index + 1

    while index < len(lines):
        next_line = lines[index].strip()
        if command.endswith("\\") or next_line.startswith("|"):
            command = f"{command.rstrip('\\').rstrip()} {next_line}"
            index += 1
            continue
        break

    return normalize_shell_command(command), index


def contains_approle_secret_id_literal(content: str) -> bool:
    for match in APPROLE_SECRET_ID_PATTERN.finditer(content):
        raw_value = match.group("value").strip()
        normalized_value = raw_value.strip("'\"").strip()
        if normalized_value in APPROLE_ALLOWED_TOKENS:
            continue
        if APPROLE_ALLOWED_JINJA_EXPRESSION.fullmatch(normalized_value):
            continue
        if normalized_value.startswith("!vault"):
            continue
        return True
    return False


def is_allowed_credential_value(raw_value: str, name: str = "") -> bool:
    """True when a value assigned to a credential-named key is not a literal secret."""
    value = raw_value.split(" #", 1)[0].strip().strip("'\"").strip()
    if value.startswith(("/", "~", "secret/")) or value in {"[]", "{}"} or any(ch.isspace() for ch in value):
        return True  # path/Vault reference, empty collection, or prose message
    if name and value.lower() == name.lower():
        return True  # enum-style label, e.g. STALE_FENCING_TOKEN = "STALE_FENCING_TOKEN"
    if name.lower().endswith("_env") and re.fullmatch(r"[A-Z][A-Z0-9_]*", value):
        return True  # environment variable NAME (a reference), e.g. api_key_env: VLLM_API_KEY
    if value in {"", "null", "Null", "NULL", "~", "None", "true", "false", "True", "False"}:
        return True
    if value.startswith(("{{", "{%", "!vault", "|", ">", "&", "*")):
        return True
    if "lookup(" in value or "REPLACE_ME" in value or value.startswith(("${", "$(")):
        return True
    return value in CREDENTIAL_FIXTURE_ALLOWLIST


def _python_literal_credential_violations(content: str) -> list[str]:
    try:
        module = ast.parse(content)
    except SyntaxError:
        return []
    hits: list[str] = []

    def check(name: str | None, value: ast.AST | None, lineno: int) -> None:
        if name is None or not CREDENTIAL_NAME_PATTERN.search(name):
            return
        if CREDENTIAL_REFERENCE_NAME_SUFFIX.search(name):
            return
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            if not is_allowed_credential_value(value.value, name):
                hits.append(f"line {lineno}: {name}")

    def target_name(node: ast.AST) -> str | None:
        if isinstance(node, ast.Name):
            return node.id
        if isinstance(node, ast.Attribute):
            return node.attr
        return None

    for node in ast.walk(module):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                check(target_name(target), node.value, node.lineno)
        elif isinstance(node, ast.AnnAssign):
            check(target_name(node.target), node.value, node.lineno)
        elif isinstance(node, ast.keyword):
            check(node.arg, node.value, getattr(node.value, "lineno", 0))
        elif isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values):
                if isinstance(key, ast.Constant) and isinstance(key.value, str):
                    check(key.value, value, key.lineno)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            args = node.args
            positional = args.posonlyargs + args.args
            for arg, default in zip(positional[len(positional) - len(args.defaults):], args.defaults):
                check(arg.arg, default, default.lineno)
            for arg, default in zip(args.kwonlyargs, args.kw_defaults):
                check(arg.arg, default, getattr(default, "lineno", 0))
    return hits


ENV_CREDENTIAL_LINE_PATTERN = re.compile(
    r'^\s*(?:Environment=["\x27]?|export\s+)?(?P<key>[A-Z_][A-Z0-9_]*)=(?P<value>.+)$'
)


def _yaml_literal_credential_violations(content: str, source_name: str = "") -> list[str]:
    hits: list[str] = []
    for lineno, line in enumerate(content.splitlines(), start=1):
        if line.lstrip().startswith("#"):
            continue
        match = YAML_CREDENTIAL_LINE_PATTERN.match(line) or ENV_CREDENTIAL_LINE_PATTERN.match(line)
        key = match.group("key") if match else ""
        if not match or not CREDENTIAL_NAME_PATTERN.search(key) or CREDENTIAL_REFERENCE_NAME_SUFFIX.search(key):
            continue
        # This gateway setting measures inference latency in milliseconds.
        if (
            source_name == "roles/orchestrator_gateway/defaults/main.yml"
            and key == "orchestrator_gateway_first_token_timeout_ms"
            and re.fullmatch(r"[1-9][0-9]{0,8}", match.group("value"))
        ):
            continue
        if not is_allowed_credential_value(match.group("value"), key):
            hits.append(f"line {lineno}: {match.group('key')}")
    return hits


def find_literal_credentials(content: str, source_name: str) -> list[str]:
    """Literal values assigned to password/secret/token/api_key-style names (YAML and Python)."""
    if source_name.endswith(".py"):
        return _python_literal_credential_violations(content)
    if source_name.endswith((".yml", ".yaml", ".j2", ".env", ".service")):
        return _yaml_literal_credential_violations(content, source_name)
    return []


def iter_credential_scan_files() -> list[Path]:
    roots = set(PRODUCTION_SCAN_ROOTS) | set(CREDENTIAL_SCAN_ROOTS)
    files: list[Path] = []
    for root_name in sorted(roots):
        root_path = REPO_ROOT / root_name
        if not root_path.exists():
            continue
        for path in root_path.rglob("*"):
            if (
                path.is_file()
                and path.suffix in CREDENTIAL_SCAN_SUFFIXES
                and not is_path_excluded(path, REPO_ROOT)
                and is_scannable_text_file(path)
            ):
                files.append(path)
    return sorted(set(files))


def find_banned_content(content: str, source_name: str = "inline.yml") -> list[str]:
    violations: list[str] = []
    if contains_mutable_latest_violation(content):
        violations.append("mutable_latest")
    for label, pattern in RAW_BANNED_PATTERNS.items():
        if pattern.search(content):
            violations.append(label)
    violations.extend(find_pipe_to_shell_violation(content, source_name))
    if re.search(r"^\s*ignore_errors\s*:\s*(?:true|yes)\s*$", content, re.IGNORECASE | re.MULTILINE):
        violations.append("blanket_ignore_errors")
    if contains_approle_secret_id_literal(content):
        violations.append("approle_secret_id_literal")
    return sorted(set(violations))


class NoSecretsPatternTests(unittest.TestCase):
    def test_iter_production_files_scans_playbooks_directory(self) -> None:
        production_files = {path.relative_to(REPO_ROOT).as_posix() for path in iter_production_files()}

        self.assertIn("playbooks/baseline.yml", production_files)
        self.assertNotIn("baseline.yml", production_files)

    def test_mutable_latest_detects_real_container_reference_usage(self) -> None:
        self.assertTrue(contains_mutable_latest_violation('tag: "latest"\n'))
        self.assertTrue(contains_mutable_latest_violation("container_image: latest\n"))
        self.assertTrue(
            contains_mutable_latest_violation(
                "container_images:\n"
                "  - ghcr.io/example/service:latest\n"
            )
        )
        self.assertTrue(
            contains_mutable_latest_violation(
                "image: ghcr.io/example/service:latest\n"
            )
        )
        self.assertTrue(
            contains_mutable_latest_violation(
                "community.docker.docker_image:\n"
                "  name: ghcr.io/example/service:latest\n"
            )
        )
        self.assertFalse(contains_mutable_latest_violation("latest_release_channel: stable\n"))
        self.assertFalse(contains_mutable_latest_violation("msg: latest packages are handled elsewhere\n"))

    def test_pipe_to_shell_detects_actual_shell_commands(self) -> None:
        self.assertIn("curl_pipe_shell", find_banned_content("shell: curl -fsSL https://example.test/install.sh | bash\n"))
        self.assertIn("curl_pipe_shell", find_banned_content("shell: curl https://example.test/bootstrap | sh -s -- --flag\n"))
        self.assertIn("wget_pipe_shell", find_banned_content("shell: wget -qO- https://example.test/install | bash\n"))
        self.assertIn(
            "curl_pipe_shell",
            find_banned_content(
                "raw: curl https://example.test/install | bash\n"
            ),
        )
        self.assertIn(
            "curl_pipe_shell",
            find_banned_content(
                "action: ansible.builtin.shell set -o pipefail && curl -fsSL https://example.test/install.sh | bash\n"
            ),
        )
        self.assertIn(
            "curl_pipe_shell",
            find_banned_content(
                "action: ansible.builtin.shell\n"
                "args:\n"
                "  cmd: set -o pipefail && curl https://example.test/install | bash\n"
            ),
        )
        self.assertIn(
            "curl_pipe_shell",
            find_banned_content(
                "local_action: ansible.builtin.shell set -o pipefail && curl https://example.test/install | bash\n"
            ),
        )
        self.assertIn(
            "curl_pipe_shell",
            find_banned_content(
                "local_action: ansible.builtin.shell\n"
                "args:\n"
                "  cmd: set -o pipefail && curl https://example.test/install | bash\n"
            ),
        )
        self.assertIn(
            "curl_pipe_shell",
            find_banned_content(
                "action:\n"
                "  module: ansible.builtin.shell set -o pipefail && curl https://example.test/install | bash\n"
            ),
        )
        self.assertIn(
            "curl_pipe_shell",
            find_banned_content(
                "action:\n"
                "  module: ansible.builtin.shell\n"
                "  args:\n"
                "    cmd: set -o pipefail && curl https://example.test/install | bash\n"
            ),
        )
        self.assertIn(
            "curl_pipe_shell",
            find_banned_content(
                "ansible.builtin.shell:\n"
                "  cmd: set -o pipefail && curl https://example.test/install | bash\n"
            ),
        )
        self.assertIn(
            "curl_pipe_shell",
            find_banned_content(
                "action: ansible.builtin.raw curl https://example.test/install | bash\n"
            ),
        )
        self.assertIn(
            "curl_pipe_shell",
            find_banned_content(
                "shell: |\n"
                "  curl -fsSL https://example.test/install.sh\n"
                "  | bash\n"
            ),
        )
        self.assertEqual([], find_banned_content("shell: curl -fsSLO https://example.test/archive.tar.gz\n"))

    def test_pipe_to_shell_does_not_flag_comments_or_explanatory_strings(self) -> None:
        self.assertEqual(
            [],
            find_banned_content(
                '# Do not run curl https://example.test/install.sh | bash in docs.\n'
            ),
        )
        self.assertEqual(
            [],
            find_banned_content(
                'msg: "Avoid cargo-culting curl https://example.test/install.sh | bash"\n'
            ),
        )
        self.assertEqual(
            [],
            find_banned_content(
                'notes: "The string curl https://example.test/install.sh | bash is documentation only."\n'
            ),
        )
        self.assertEqual(
            [],
            find_banned_content(
                '@echo "Avoid curl https://example.test/install.sh | bash in docs."\n'
            , source_name="Makefile"),
        )
        self.assertEqual(
            [],
            find_banned_content(
                '{# Example only: curl https://example.test/install.sh | bash #}\n'
            ),
        )
        self.assertEqual(
            [],
            find_banned_content(
                "notes: |\n"
                "  curl https://example.test/install.sh | bash\n"
                "  is forbidden in real commands but this field is explanatory.\n"
            ),
        )

    def test_pipe_to_shell_detects_makefile_recipes_and_line_continuations(self) -> None:
        self.assertIn(
            "curl_pipe_shell",
            find_banned_content(
                "install:\n"
                "\tcurl -fsSL https://example.test/install.sh | bash\n"
            , source_name="Makefile"),
        )
        self.assertIn(
            "wget_pipe_shell",
            find_banned_content(
                "install:\n"
                "\twget -qO- https://example.test/install.sh \\\n"
                "\t| sh\n"
            , source_name="Makefile"),
        )

    def test_pipe_to_shell_detects_j2_shell_templates_and_skips_j2_comments(self) -> None:
        self.assertIn(
            "curl_pipe_shell",
            find_banned_content(
                "#!/usr/bin/env bash\n"
                "curl -fsSL {{ installer_url }} | bash\n"
            , source_name="templates/install.sh.j2"),
        )
        self.assertIn(
            "curl_pipe_shell",
            find_banned_content(
                "#!/usr/bin/env bash\n"
                "sudo curl -fsSL {{ installer_url }} | bash\n"
            , source_name="templates/install.sh.j2"),
        )
        self.assertIn(
            "curl_pipe_shell",
            find_banned_content(
                "#!/usr/bin/env bash\n"
                "if command -v curl >/dev/null; then curl -fsSL {{ installer_url }} | bash; fi\n"
            , source_name="templates/install.sh.j2"),
        )
        self.assertEqual(
            [],
            find_banned_content(
                "{# curl https://example.test/install.sh | bash #}\n"
            , source_name="templates/install.sh.j2"),
        )
        self.assertEqual(
            [],
            find_banned_content(
                "{#\n"
                "curl https://example.test/install.sh | bash\n"
                "#}\n"
                "printf 'safe template'\n"
            , source_name="templates/install.sh.j2"),
        )

    def test_approle_secret_id_detection_catches_literal_values_and_allows_templates(self) -> None:
        self.assertTrue(contains_approle_secret_id_literal("vault_approle_secret_id: super-secret-id\n"))
        self.assertTrue(contains_approle_secret_id_literal("approle_secret_id: 01234567-89ab-cdef\n"))
        self.assertTrue(
            contains_approle_secret_id_literal(
                'approle_secret_id: "{{ lookup_value }} literal-secret"\n'
            )
        )
        self.assertFalse(contains_approle_secret_id_literal("approle_secret_id: '{{ vault_approle_secret_id }}'\n"))
        self.assertFalse(contains_approle_secret_id_literal("secret_id: placeholder\n"))

    def test_requirements_txt_pins_pyyaml_directly(self) -> None:
        content = (REPO_ROOT / "requirements.txt").read_text(encoding="utf-8")
        match = REQUIREMENTS_PIN_PATTERN.search(content)

        self.assertIsNotNone(match, "requirements.txt must pin PyYAML directly")
        self.assertEqual("6.0.3", match.group("version"))


class NoSecretsRepositoryTests(unittest.TestCase):
    def collect_repository_violations(self, fixtures: dict[str, str]) -> tuple[set[str], list[str]]:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp_root = Path(temp_dir)
            for relpath, content in fixtures.items():
                path = temp_root / relpath
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content, encoding="utf-8")

            original_root = globals()["REPO_ROOT"]
            try:
                globals()["REPO_ROOT"] = temp_root
                scanned_paths = {
                    path.relative_to(temp_root).as_posix() for path in iter_production_files()
                }
                violations = []
                for path in iter_production_files():
                    relative_path = path.relative_to(temp_root).as_posix()
                    content = read_scannable_text(path)
                    if content is None:
                        continue
                    for violation in find_banned_content(content, relative_path):
                        violations.append(f"{relative_path}: {violation}")
            finally:
                globals()["REPO_ROOT"] = original_root

        return scanned_paths, violations

    def test_production_scope_scans_declared_text_files_and_excludes_non_production_paths(self) -> None:
        scanned_paths, violations = self.collect_repository_violations(
            {
                "scripts/bootstrap.sh": "curl -fsSL https://example.test/install.sh | bash\n",
                "scripts/audit.py": 'VAULT_ENV = "$ANSIBLE_VAULT_PASSWORD_FILE"\n',
                "roles/security/files/banner.txt": "approle_secret_id: literal-secret\n",
                "roles/security/templates/runtime.env": "TOKEN_SOURCE=$ANSIBLE_VAULT_PASSWORD_FILE\n",
                "roles/security/templates/agent.service": "ExecStart=/bin/sh -c 'curl -fsSL https://example.test/install.sh | bash'\n",
                "roles/security/templates/agent-alt.service": "ExecStart=/usr/bin/bash -lc 'curl -fsSL https://example.test/install.sh | bash'\n",
                "scripts/run_pipeline.py": "DOC = \"curl -fsSL https://example.test/install.sh | bash\"\n",
                "roles/security/files/entrypoint": "wget -qO- https://example.test/install.sh | sh\n",
                "docs/reference.sh": "curl -fsSL https://example.test/install.sh | bash\n",
                "tests/fixtures/example.env": "approle_secret_id: literal-secret\n",
                ".venv/bin/activate": "curl -fsSL https://example.test/install.sh | bash\n",
                "evidence/run.log": "approle_secret_id: literal-secret\n",
            }
        )

        self.assertIn("scripts/bootstrap.sh", scanned_paths)
        self.assertIn("scripts/audit.py", scanned_paths)
        self.assertIn("roles/security/files/banner.txt", scanned_paths)
        self.assertIn("roles/security/templates/runtime.env", scanned_paths)
        self.assertIn("roles/security/templates/agent.service", scanned_paths)
        self.assertIn("roles/security/templates/agent-alt.service", scanned_paths)
        self.assertIn("roles/security/files/entrypoint", scanned_paths)
        self.assertNotIn("docs/reference.sh", scanned_paths)
        self.assertNotIn("tests/fixtures/example.env", scanned_paths)
        self.assertNotIn(".venv/bin/activate", scanned_paths)
        self.assertNotIn("evidence/run.log", scanned_paths)
        self.assertIn("scripts/bootstrap.sh: curl_pipe_shell", violations)
        self.assertIn("scripts/audit.py: ansible_vault_env_reference", violations)
        self.assertIn("roles/security/files/banner.txt: approle_secret_id_literal", violations)
        self.assertIn("roles/security/templates/agent.service: curl_pipe_shell", violations)
        self.assertIn("roles/security/templates/agent-alt.service: curl_pipe_shell", violations)

    def test_python_fstring_pipeline_violation_is_detected(self) -> None:
        _, violations = self.collect_repository_violations(
            {
                "scripts/fstring_pipeline.py": (
                    "import subprocess\n"
                    "installer_url = 'https://example.test/install.sh'\n"
                    "subprocess.run(f'curl {installer_url} | bash', shell=True)\n"
                )
            }
        )

        self.assertIn("scripts/fstring_pipeline.py: curl_pipe_shell", violations)

    def test_python_subprocess_module_alias_violation_is_detected(self) -> None:
        _, violations = self.collect_repository_violations(
            {
                "scripts/subprocess_alias.py": (
                    "import subprocess as sp\n"
                    "sp.run('curl -fsSL https://example.test/install.sh | bash', shell=True)\n"
                )
            }
        )

        self.assertIn("scripts/subprocess_alias.py: curl_pipe_shell", violations)

    def test_python_imported_callable_alias_violation_is_detected(self) -> None:
        _, violations = self.collect_repository_violations(
            {
                "scripts/imported_callable_alias.py": (
                    "from subprocess import run as subrun\n"
                    "subrun('curl -fsSL https://example.test/install.sh | bash', shell=True)\n"
                )
            }
        )

        self.assertIn("scripts/imported_callable_alias.py: curl_pipe_shell", violations)

    def test_python_constant_command_violation_is_detected(self) -> None:
        _, violations = self.collect_repository_violations(
            {
                "scripts/constant_command.py": (
                    "import subprocess\n"
                    "INSTALLER_CMD = 'curl -fsSL https://example.test/install.sh | bash'\n"
                    "subprocess.run(INSTALLER_CMD, shell=True)\n"
                )
            }
        )

        self.assertIn("scripts/constant_command.py: curl_pipe_shell", violations)

    def test_repository_contains_no_banned_patterns(self) -> None:
        violations: list[str] = []
        for path in iter_production_files():
            relative_path = path.relative_to(REPO_ROOT)
            content = read_scannable_text(path)
            if content is None:
                continue
            for violation in find_banned_content(content, relative_path.as_posix()):
                violations.append(f"{relative_path}: {violation}")

        self.assertEqual([], violations, f"Found banned content: {violations}")


class LiteralCredentialTests(unittest.TestCase):
    def test_python_literal_credentials_are_flagged(self) -> None:
        source = (
            'API_KEY = "abc123notarealsecret"\n'
            'def f(auth_token="abc123notarealsecret"): pass\n'
            'cfg = {"admin_password": "hunter2hunter2"}\n'
            'client(api_key="abc123notarealsecret")\n'
        )
        self.assertEqual(4, len(find_literal_credentials(source, "x.py")))

    def test_python_non_literal_credentials_are_allowed(self) -> None:
        source = (
            'API_KEY = os.environ.get("AIHOST_WORKER_API_KEY", "")\n'
            'token = None\nsecret = ""\n'
            'password = "REPLACE_ME"\n'
            'aws = "AKIAIOSFODNN7EXAMPLE"\n'
            'api_key_name = compute()\n'
        )
        self.assertEqual([], find_literal_credentials(source, "x.py"))

    def test_env_name_reference_is_not_a_literal_secret(self) -> None:
        for allowed in (
            "api_key_env: VLLM_API_KEY\n",
            "vllm_xpu_api_key_env: SOME_KEY_NAME\n",
        ):
            self.assertEqual([], find_literal_credentials(allowed, "x.yml"))
        # A literal secret value under an _env key is still flagged.
        self.assertEqual(1, len(find_literal_credentials("api_key_env: abc123abc123\n", "x.yml")))

    def test_yaml_literal_credentials_are_flagged_and_expressions_allowed(self) -> None:
        bad = "observability_grafana_admin_password: s3cr3t-value\n  - api_key: abc123abc123\n"
        self.assertEqual(2, len(find_literal_credentials(bad, "x.yml")))
        good = (
            "password: null\n"
            "secret_key: \"\"\n"
            "token: \"{{ lookup('env', 'T') }}\"\n"
            "api_key: REPLACE_ME\n"
            "secret_id: !vault |\n"
            "# password: commented-out\n"
        )
        self.assertEqual([], find_literal_credentials(good, "x.yml"))

    def test_gateway_latency_exception_is_scoped(self) -> None:
        source = "roles/orchestrator_gateway/defaults/main.yml"
        key = "orchestrator_gateway_first_token_timeout_ms"
        self.assertEqual([], find_literal_credentials(f"{key}: 45000", source))
        for name, value, path in (
            (key, "example-literal", source),
            (key, "45000", "other.yml"),
            ("gateway_token", "45000", source),
            (key, "45000 # extra", source),
        ):
            with self.subTest(name=name, path=path, value=value):
                self.assertEqual([f"line 1: {name}"], find_literal_credentials(f"{name}: {value}", path))

    def test_repository_has_no_literal_credentials(self) -> None:
        violations: list[str] = []
        for path in iter_credential_scan_files():
            content = read_scannable_text(path)
            if content is None:
                continue
            relative_path = path.relative_to(REPO_ROOT).as_posix()
            violations.extend(f"{relative_path}: {hit}" for hit in find_literal_credentials(content, relative_path))
        self.assertEqual([], violations, "Literal credentials found (use env vars, Vault, or REPLACE_ME): " + "; ".join(violations))

    def test_credential_scan_covers_active_code(self) -> None:
        scanned = {path.relative_to(REPO_ROOT).parts[0] for path in iter_credential_scan_files()}
        self.assertTrue({"orchestrator_gateway", "orchestrator_runtime"} <= scanned)
        self.assertTrue({"tasks", "roles", "filter_plugins", "playbooks", "scripts"} <= scanned)
        self.assertTrue({"tools", "observability"} <= scanned)


class RuntimeCredentialTests(unittest.TestCase):
    def test_environment_assignments_in_templates_are_scanned_without_echoing_values(self) -> None:
        for line in ["Environment=AUTH_TOKEN=hunter2hunter2", "GF_SECURITY_ADMIN_PASSWORD=hunter2hunter2"]:
            self.assertEqual(["line 1: " + line.split("=")[-2]], find_literal_credentials(line, "example.env.j2"))
        self.assertEqual([], find_literal_credentials("AUTH_TOKEN={{ renderer_token }}", "example.env.j2"))

    def test_grafana_secrets_require_verified_tmpfs_and_private_writes(self) -> None:
        tasks = yaml.safe_load((REPO_ROOT / "roles/vault_secrets/tasks/main.yml").read_text())
        publication = tasks[-1]
        self.assertEqual(publication["always"][0]["ansible.builtin.file"]["state"], "absent")
        tasks = tasks[:-1] + publication["block"]
        writes = [task for task in tasks if "ansible.builtin.template" in task]
        self.assertEqual(len(writes), 1)
        self.assertIn("tmpfs", str(tasks[:tasks.index(writes[0])]))
        write = writes[0]
        self.assertIs(write["no_log"], True)
        self.assertIs(write["diff"], False)
        config = write["ansible.builtin.template"]
        self.assertEqual(tasks[-4]["ansible.builtin.tempfile"]["path"], "/run")
        self.assertTrue(config["dest"].startswith("{{ vault_secrets_stage.path }}/"))
        self.assertEqual(("root", "0600"), (config["owner"], config["mode"]))
        templates = REPO_ROOT / "roles/observability/templates"
        for suffix, filename in (("", "admin.env"), ("-image-renderer", "renderer.env")):
            unit = (templates / f"aihost-observability-grafana{suffix}.service.j2").read_text()
            self.assertIn(f"EnvironmentFile=/run/aihost-observability/{filename}", unit)
            self.assertNotRegex(unit, r"(?i)Environment=.*(password|token|secret)=")
        renderer = (templates / "grafana-renderer.env.j2").read_text()
        self.assertIn("AUTH_TOKEN=", renderer)
        self.assertNotRegex(renderer, "admin_password|secret_key")

    def test_grafana_cleanup_requires_enabled_renderer_activation(self) -> None:
        from jinja2 import Environment

        tasks = yaml.safe_load((REPO_ROOT / "roles/observability/tasks/main.yml").read_text())
        handoff = next(t for t in tasks if t["name"] == "Retire legacy Grafana credentials after activation")
        guard = handoff["block"][1]["ansible.builtin.shell"]
        environment = Environment()
        environment.filters["bool"] = bool
        template = environment.from_string(guard)
        stub = """
        systemctl() {
            case "$*" in
                *is-active*renderer*) test "$STATE" != down ;;
                *show*renderer*)
                    test "$STATE" != stale || return 0
                    echo '/run/aihost-observability/renderer.env (ignore_errors=no)' ;;
                *is-active*) return 0 ;;
                *show*) echo '/run/aihost-observability/admin.env (ignore_errors=no)' ;;
                *) return 1 ;;
            esac
        }
        """
        for enabled, state, allowed in [(True, "down", False), (True, "stale", False),
                                        (True, "ready", True), (False, "down", True)]:
            with self.subTest(enabled=enabled, state=state):
                script = template.render(observability_grafana_image_renderer_enabled=enabled)
                result = subprocess.run(["/bin/sh", "-c", stub + script], env={"STATE": state}, timeout=5)
                self.assertEqual(result.returncode == 0, allowed)

    def test_grafana_legacy_cleanup_follows_verified_activation(self) -> None:
        roles = REPO_ROOT / "roles"
        staging = (roles / "vault_secrets/tasks/main.yml").read_text()
        self.assertNotIn("/grafana/admin.env", staging)
        tasks = yaml.safe_load((roles / "observability/tasks/main.yml").read_text())
        names = [task["name"] for task in tasks]
        handoff = tasks[names.index("Retire legacy Grafana credentials after activation")]
        self.assertGreater(tasks.index(handoff), names.index("Enable and start observability services"))
        self.assertIn("not ansible_check_mode", handoff["when"])
        self.assertIn("observability_legacy_admin.stat.exists", handoff["when"])
        flush, verify, health, cleanup = handoff["block"]
        self.assertEqual(flush["ansible.builtin.meta"], "flush_handlers")
        self.assertIn("/run/aihost-observability/admin.env", verify["ansible.builtin.shell"])
        self.assertIn("aihost-observability-secrets.service", verify["ansible.builtin.shell"])
        self.assertIn("/api/health", health["ansible.builtin.uri"]["url"])
        self.assertEqual(cleanup["ansible.builtin.file"]["state"], "absent")
        self.assertTrue(cleanup["ansible.builtin.file"]["path"].endswith("/grafana/admin.env"))

    def test_reboot_requires_host_encrypted_environment_restoration(self) -> None:
        templates = REPO_ROOT / "roles/observability/templates"
        unit_name = "aihost-observability-secrets.service"
        for suffix in ("", "-image-renderer"):
            unit = (templates / f"aihost-observability-grafana{suffix}.service.j2").read_text()
            self.assertIn(f"Requires={unit_name}", unit)
            self.assertIn(f"After={unit_name}", unit)
        restore = (templates / f"{unit_name}.j2").read_text()
        self.assertIn("LoadCredentialEncrypted=grafana.tar:", restore)
        self.assertIn("TimeoutStartSec=15", restore)
        self.assertIn("tmpfs", restore)
        self.assertIn("UMask=0077", restore)

    def test_envelope_is_idempotent_and_failed_rotation_preserves_previous_pair(self) -> None:
        tasks = yaml.safe_load((REPO_ROOT / "roles/vault_secrets/tasks/main.yml").read_text())
        command = next(t["ansible.builtin.shell"] for t in tasks[-1]["block"] if "ansible.builtin.shell" in t)
        with tempfile.TemporaryDirectory() as tmp:
            # Substitute the host-key provider, never create a system key or touch system paths.
            root = Path(tmp)
            command = command.replace("/etc/", f"{root}/")
            active = root / "live"
            active.mkdir(mode=0o700)
            stage = root / "stage"
            stage.mkdir(mode=0o700)
            command = command.replace("/run/aihost-observability", str(active))
            command = command.replace("600:0:0", f"600:{os.getuid()}:{os.getgid()}")
            helper = root / "systemd-creds"
            helper.write_text(
                '#!/bin/bash\nif [ "$1" = decrypt ]; then base64 -d "$3"; '
                'elif [ "$FAIL_SEAL" = 1 ]; then exit 1; else base64; fi\n'
            )
            helper.chmod(0o700)
            for name in ("admin.env", "renderer.env"):
                (stage / name).write_text("fixture")
                (stage / name).chmod(0o600)

            def seal(fail: bool = False) -> subprocess.CompletedProcess[str]:
                return subprocess.run(
                    ["bash", "-c", command], timeout=5, cwd=stage, capture_output=True, text=True,
                    env={"PATH": tmp + os.pathsep + os.defpath, "FAIL_SEAL": str(int(fail))},
                )

            envelope = root / "aihost-grafana.cred"
            self.assertEqual("sealed", seal().stdout.strip())
            original = envelope.read_bytes()
            pending = root / "live.reload-pending"
            for name in ("admin.env", "renderer.env"):
                (stage / name).write_text("fixture")
                (stage / name).chmod(0o600)
            self.assertEqual("sealed", seal().stdout.strip())
            handlers = yaml.safe_load((REPO_ROOT / "roles/observability/handlers/main.yml").read_text())
            ack = next(t for t in handlers if t["name"] == "Confirm Grafana credential activation")
            self.assertIn("observability_restart_results is succeeded", ack["when"])
            self.assertIn(ack["name"], tasks[-1]["block"][-1]["notify"])
            script = ack["ansible.builtin.shell"].replace("/run/aihost-observability", str(active))
            for generation in ("stale", str(stage)):
                subprocess.run(["bash", "-c", script], check=True, capture_output=True, timeout=5,
                               env={"PATH": os.defpath, "PUBLISHED_STAGE": generation})
                self.assertEqual(pending.exists(), generation == "stale")
            self.assertEqual("", seal().stdout)
            for name in ("admin.env", "renderer.env"):
                (stage / name).write_text("changed fixture")
            self.assertNotEqual(0, seal(fail=True).returncode)
            self.assertEqual(original, envelope.read_bytes())
            previous = root / "previous"
            envelope.rename(previous)
            envelope.mkdir()
            self.assertNotEqual(0, seal().returncode)
            envelope.rmdir()
            previous.rename(envelope)
            extra = active / "unrelated"
            extra.write_text("preserve")
            self.assertNotEqual(0, seal().returncode)
            self.assertEqual(extra.read_text(), "preserve")
            extra.unlink()
            for name in ("admin.env", "renderer.env"):
                self.assertEqual((active / name).read_text(), "fixture")
            normal = command
            command = command.replace("os.replace(archive, target)", "os.replace(archive, target); os._exit(77)")
            self.assertEqual(77, seal().returncode)
            command = normal
            self.assertNotEqual(original, envelope.read_bytes())
            for name in ("admin.env", "renderer.env"):
                self.assertEqual((active / name).read_text(), "fixture")
            self.assertTrue(pending.is_file())
            self.assertEqual("sealed", seal().stdout.strip())
            self.assertNotEqual(original, envelope.read_bytes())
            for name in ("admin.env", "renderer.env"):
                self.assertEqual((active / name).read_text(), "changed fixture")

    def test_vault_helper_output_is_private_including_retry_and_rollback(self) -> None:
        path = REPO_ROOT / "roles/vault_platform_credentials/tasks/main.yml"

        def commands(tasks):
            for task in tasks:
                if "ansible.builtin.command" in task:
                    yield task
                for branch in ("block", "rescue", "always"):
                    yield from commands(task.get(branch, []))

        helpers = list(commands(yaml.safe_load(path.read_text())))
        self.assertGreaterEqual(len(helpers), 2)
        self.assertEqual([], [task["name"] for task in helpers if task.get("no_log") is not True])

    def test_gateway_reads_systemd_credential_instead_of_persistent_file(self) -> None:
        unit = (REPO_ROOT / "roles/orchestrator_gateway/templates/orchestrator-gateway.service.j2").read_text()
        self.assertIn("Environment=ORCHESTRATOR_CLIENT_TOKEN_FILE=%d/client-token", unit)


if __name__ == "__main__":
    unittest.main()


def test_readiness_never_exposes_bearer_in_curl_arguments():
    source = (Path(__file__).resolve().parents[1] / "roles/vllm_xpu/files/vllm-readiness-probe.sh").read_text()
    assert '-H "Authorization:' not in source
    assert "curl -H @-" in source


def test_vault_clients_cannot_silently_fall_back_to_local_generation():
    import yaml

    source = Path(__file__).resolve().parents[1] / "roles/orchestrator_gateway/tasks/main.yml"
    tasks = yaml.safe_load(source.read_text())
    legacy = next(t["block"] for t in tasks if t["name"] == "Preserve or generate gateway client credential")
    for group, register in [(legacy, "_orchestrator_gateway_existing_client_token"),
                            (tasks, "_orchestrator_gateway_client_tokens")]:
        index = next(i for i, task in enumerate(group) if task.get("register") == register)
        guard = group[index + 1]
        assert guard["no_log"] is True and "ansible.builtin.assert" in guard
        assert "orchestrator_gateway_vault_managed_clients" in str(guard["when"])
        assert "b64decode | trim | length > 0" in str(guard["ansible.builtin.assert"])
