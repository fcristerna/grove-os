"""Single-request, bounded SQLite actor; no sockets or dynamic root input.

The controller supplies a fixed store, role, root and binding in argv. The
HTTP request can only supply a validated operation and params over stdin.
Native profiles are applied by the parent before invoking this process.
"""

import json
import sys
import sqlite3
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

STORES = {
    "workspace": "workspace_store",
    "finance": "finance_store",
    "attention": "attention_store",
}
ROLES = {"reader", "writer", "bootstrap", "backup"}
SCHEMA = "grove-app-leaf-result/v1"
MAX_INPUT = 65536
MAX_PARAMS = 32768
MAX_OUTPUT = 4194304
MAX_SNAPSHOT = 134217728


def no_duplicates(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate_json_key")
        value[key] = item
    return value


def loads(raw):
    return json.loads(
        raw,
        object_pairs_hook=no_duplicates,
        parse_constant=lambda _: (_ for _ in ()).throw(ValueError("non_finite_number")),
    )


def encoded(value):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def bounded(value):
    stack = [(value, 0)]
    count = 0
    while stack:
        node, depth = stack.pop()
        count += 1
        if count > 4096 or depth > 16:
            raise ValueError("request_complexity")
        if isinstance(node, dict):
            if any(not isinstance(key, str) for key in node):
                raise ValueError("invalid_key")
            stack.extend((item, depth + 1) for item in node.values())
        elif isinstance(node, list):
            stack.extend((item, depth + 1) for item in node)
        elif node is not None and type(node) not in (str, int, float, bool):
            raise ValueError("invalid_value")


def main():
    if len(sys.argv) != 5:
        raise ValueError("invalid_invocation")
    store, role, fixed_root, raw_binding = sys.argv[1:]
    if store not in STORES or role not in ROLES:
        raise ValueError("invalid_invocation")
    # Import only one fixed sibling pure module from this immutable code root.
    module = __import__(STORES[store])
    binding = loads(raw_binding)
    module.validate_binding(binding)
    if raw_binding.encode() != encoded(binding):
        raise ValueError("noncanonical_binding")
    root = Path(fixed_root)
    if not root.is_absolute() or ".." in root.parts or str(root) != fixed_root:
        raise ValueError("invalid_root")
    raw = sys.stdin.buffer.read(MAX_INPUT + 1)
    if len(raw) > MAX_INPUT:
        raise ValueError("request_limit")
    request = loads(raw)
    bounded(request)
    if not isinstance(request, dict) or set(request) != {"operation", "params"}:
        raise ValueError("invalid_request")
    operation, params = request["operation"], request["params"]
    if type(operation) is not str:
        raise ValueError("invalid_operation")
    allowed = {
        "reader": {"read", "get"}
        | ({"search"} if store == "workspace" else {"replay"} if store == "attention" else set()),
        "writer": {"write"},
        "bootstrap": {"init"},
        "backup": {"backup", "snapshot"},
    }
    if operation not in allowed[role]:
        raise ValueError("operation_denied")
    if len(encoded(params)) > MAX_PARAMS:
        raise ValueError("request_limit")
    try:
        value = module.dispatch(root, operation, params, binding=binding)
    except module.StoreError as error:
        value = {"status": error.status, "error": error.code}
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError):
        value = {"status": 503, "error": "store_unavailable"}
    response = {
        "schema": SCHEMA,
        "binding": binding,
        "store": store,
        "operation": operation,
        "value": value,
    }
    result = encoded(response)
    if len(result) > (MAX_SNAPSHOT if role == "backup" and operation == "snapshot" else MAX_OUTPUT):
        response["value"] = {"status": 503, "error": "response_limit"}
        result = encoded(response)
    sys.stdout.buffer.write(result + b"\n")
    sys.stdout.buffer.flush()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        sys.stderr.write("app_leaf_rejected\n")
        sys.stderr.flush()
        sys.exit(2)
