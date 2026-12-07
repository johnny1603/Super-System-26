"""Nothing is deleted when a client leaves or is deleted: he keeps his media (the owner, 2026-12-07; terms s9_p4).

Deleting a client (client_deletion.delete_clients, the admin's single and bulk delete), closing or transferring an
account (api_server._offboard_client, with its archive + purge) and the connection revokes they run must NEVER remove
the client's media folder or a file in it.

HOW IT IS PROVEN. The test walks the CALL GRAPH from those entry points through every function of the repo they can
reach (calls by name in the same module, `module.function` through the module's imports, `from x import f`), and fails
when any reachable function calls one of the calls that remove Drive media:
    drive_service.delete_file / trash_file, media_inventory.delete / _delete_drive_file / run_retention(_for)
It also fails if the walk stops reaching the code it must cover (a refactor that hides a path from the test).
"""
import ast
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENTRY = [("core.client_deletion", "delete_clients"), ("core.client_deletion", "delete_client_full"),
         ("core.api_server", "_offboard_client"), ("core.api_server", "_archive_and_purge_client"),
         ("core.api_server", "_revoke_grant"), ("core.api_server", "client_close_account")]
FORBIDDEN = {("core.drive_service", "delete_file"), ("core.drive_service", "trash_file"),
             ("core.media_inventory", "delete"), ("core.media_inventory", "_delete_drive_file"),
             ("core.media_inventory", "run_retention"), ("core.media_inventory", "run_retention_for")}
MUST_REACH = {("core.client_deletion", "delete_clients"), ("core.google_data_purge", "end_of_client")}


def _modules():
    out = {}
    for package in ("core", "agents"):
        for name in os.listdir(os.path.join(ROOT, package)):
            if name.endswith(".py"):
                path = os.path.join(ROOT, package, name)
                with open(path, encoding="utf-8") as f:
                    out[f"{package}.{name[:-3]}"] = ast.parse(f.read())
    return out


def _aliases(module: str, tree, node=None) -> dict:
    """alias -> module, alias -> (module, function), from the module's imports and the function's own."""
    names = {}
    for n in ast.walk(node if node is not None else tree):
        if isinstance(n, ast.ImportFrom) and n.module:
            for a in n.names:
                full = f"{n.module}.{a.name}"
                names[a.asname or a.name] = full if full.count(".") == 1 and full.split(".")[0] in ("core", "agents") \
                    else (n.module, a.name)
        elif isinstance(n, ast.Import):
            for a in n.names:
                if a.name.split(".")[0] in ("core", "agents"):
                    names[a.asname or a.name.split(".")[-1]] = a.name
    return names


_CACHE = {}


def walk(entry: list):
    """(every function reached, every forbidden call found)."""
    if not _CACHE:
        _CACHE["mods"] = _modules()
    mods = _CACHE["mods"]
    if True:
        funcs = {}
        for mod, tree in mods.items():
            for n in ast.walk(tree):
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    funcs.setdefault((mod, n.name), n)
        module_aliases = {mod: _aliases(mod, tree) for mod, tree in mods.items()}
        seen, todo, hits = set(), list(entry), []
        while todo:
            key = todo.pop()
            if key in seen or key not in funcs:
                continue
            seen.add(key)
            mod, node = key[0], funcs[key]
            names = {**module_aliases[mod], **_aliases(mod, None, node)}
            for call in ast.walk(node):
                target = None
                if isinstance(call, ast.Call):
                    f = call.func
                elif isinstance(call, ast.keyword) and isinstance(call.value, ast.Name):
                    f = call.value                       # a function handed on (revoke=_revoke_grant)
                else:
                    continue
                if isinstance(f, ast.Name):
                    bound = names.get(f.id)
                    target = bound if isinstance(bound, tuple) else (mod, f.id)
                elif isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name):
                    bound = names.get(f.value.id)
                    if isinstance(bound, str):
                        target = (bound, f.attr)
                if not target:
                    continue
                if target in FORBIDDEN:
                    hits.append(f"{mod}.{key[1]} -> {target[0]}.{target[1]}")
                todo.append(target)
    return seen, hits


class DepartureKeepsMedia(unittest.TestCase):
    def test_no_path_from_deletion_or_departure_removes_media(self):
        seen, hits = walk(ENTRY)
        self.assertEqual(hits, [], "a deletion / departure path removes the client's media")
        for must in MUST_REACH:
            self.assertIn(must, seen, f"the walk no longer reaches {must}")
        self.assertGreater(len(seen), 40)

    def test_the_walk_does_catch_a_removal(self):
        _, hits = walk([("core.media_inventory", "delete")])          # the media tab's own delete: it DOES remove
        self.assertTrue(any("drive_service.delete_file" in h for h in hits), hits)

    def test_the_rule_is_written_where_the_deletion_lives(self):
        with open(os.path.join(ROOT, "core", "client_deletion.py"), encoding="utf-8") as f:
            self.assertIn("are NEVER touched", f.read())


if __name__ == "__main__":
    unittest.main()
