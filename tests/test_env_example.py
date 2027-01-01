"""`.env.example` lists exactly the environment variables the bot reads.

It is the only place a deployer learns a setting exists: a variable read in code but missing
here (YOUTUBE_API_KEY once was) is a feature that silently never turns on, and one listed here
but no longer read is a knob that does nothing.
"""

import ast
import re
import unittest
from pathlib import Path
from typing import Dict, List, Set, Tuple

REPO_ROOT = Path(__file__).parent.parent
SOURCE_ROOT = REPO_ROOT / "ongabot"
ENV_EXAMPLE = REPO_ROOT / ".env.example"

_EXAMPLE_KEY_RE = re.compile(r"^([A-Z][A-Z0-9_]*)=", re.MULTILINE)


def _is_env_read(node: ast.AST) -> bool:
    """os.getenv(...) or os.environ.get(...)."""
    if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute) or not node.args:
        return False
    func = node.func
    if func.attr == "getenv":
        return isinstance(func.value, ast.Name) and func.value.id == "os"
    return (
        func.attr == "get"
        and isinstance(func.value, ast.Attribute)
        and func.value.attr == "environ"
        and isinstance(func.value.value, ast.Name)
        and func.value.value.id == "os"
    )


def _string(node: ast.AST) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _module_name(path: Path) -> str:
    """The name the bot imports a module by: `utils.secret`, or `handler` for handler/__init__.py."""
    parts = path.relative_to(SOURCE_ROOT).with_suffix("").parts
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def _read_through(arg: ast.expr, params: List[str]) -> Tuple[int, str] | None:
    """For a read of a helper's parameter: its index and what the helper appends to it.

    Covers `name` and `f"{name}_FILE"`.
    """
    suffix = ""
    if isinstance(arg, ast.JoinedStr) and arg.values and isinstance(arg.values[0], ast.FormattedValue):
        rest = [_string(part) for part in arg.values[1:]]
        if None in rest:
            return None
        arg, suffix = arg.values[0].value, "".join(filter(None, rest))
    if isinstance(arg, ast.Name) and arg.id in params:
        return params.index(arg.id), suffix
    return None


Helpers = Dict[str, Set[Tuple[int, str]]]  # helper name -> (name parameter index, suffix) of each read


def _module_helpers(tree: ast.Module) -> Tuple[Helpers, Set[int]]:
    """The functions of one module that read a variable named by a parameter, and id() of those reads."""
    helpers: Helpers = {}
    via_helper: Set[int] = set()
    for func in (node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)):
        params = [arg.arg for arg in func.args.args]
        for call in (node for node in ast.walk(func) if _is_env_read(node)):
            read = _read_through(call.args[0], params)
            if read is not None:
                helpers.setdefault(func.name, set()).add(read)
                via_helper.add(id(call))
    return helpers, via_helper


def _imported_module(node: ast.ImportFrom, package: str) -> str:
    """The absolute name of what a `from ... import` in `package` reads from."""
    if not node.level:
        return node.module or ""
    parts = package.split(".") if package else []
    parts = parts[: len(parts) - (node.level - 1)]
    return ".".join(parts + ([node.module] if node.module else []))


def _imported_helpers(tree: ast.Module, shared: Dict[str, Helpers], package: str) -> Helpers:
    """The other modules' helpers this module can call, keyed by how it spells the call."""
    found: Helpers = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            module = _imported_module(node, package)
            for alias in node.names:
                local = alias.asname or alias.name
                # from utils.secret import read_secret
                if alias.name in shared.get(module, {}):
                    found[local] = shared[module][alias.name]
                # from utils import secret
                submodule = f"{module}.{alias.name}" if module else alias.name
                for func, reads in shared.get(submodule, {}).items():
                    found[f"{local}.{func}"] = reads
        elif isinstance(node, ast.Import):
            for alias in node.names:
                for func, reads in shared.get(alias.name, {}).items():
                    found[f"{alias.asname or alias.name}.{func}"] = reads
    return found


def _module_env_reads(
    tree: ast.Module, shared: Dict[str, Helpers] | None = None, package: str = ""
) -> Tuple[Set[str], List[str]]:
    """Variable names one module reads, and a description of every read it could not resolve.

    A name passed straight to os.getenv is read directly. One that arrives through a parameter
    of a helper (like get(env_var, ...) or read_secret(name)) is resolved from the string
    literals every call of that helper passes in that position, whether the helper is defined
    in this module or imported from one in `shared`. A helper may append to the name, so one
    call can read several variables.
    """
    names: Set[str] = set()
    unresolved: List[str] = []
    local_helpers, via_helper = _module_helpers(tree)
    helpers = {**_imported_helpers(tree, shared or {}, package), **local_helpers}

    for node in ast.walk(tree):
        if _is_env_read(node):
            name = _string(node.args[0])
            if name is not None:
                names.add(name)
            elif id(node) not in via_helper:
                unresolved.append(f"line {node.lineno}: {ast.unparse(node)}")
        elif isinstance(node, ast.Call) and ast.unparse(node.func) in helpers:
            for index, suffix in helpers[ast.unparse(node.func)]:
                name = _string(node.args[index]) if len(node.args) > index else None
                if name is None:
                    unresolved.append(f"line {node.lineno}: {ast.unparse(node)}")
                else:
                    names.add(name + suffix)
    return names, unresolved


def env_vars_read_by_bot() -> Tuple[Set[str], List[str]]:
    """Every environment variable read anywhere under ongabot/, plus unresolvable reads."""
    names: Set[str] = set()
    unresolved: List[str] = []
    trees = {path: ast.parse(path.read_text(encoding="utf-8")) for path in sorted(SOURCE_ROOT.rglob("*.py"))}
    shared = {_module_name(path): _module_helpers(tree)[0] for path, tree in trees.items()}
    for path, tree in trees.items():
        package = ".".join(path.relative_to(SOURCE_ROOT).parent.parts)
        module_names, module_unresolved = _module_env_reads(tree, shared, package)
        names |= module_names
        unresolved += [f"{path.relative_to(REPO_ROOT)} {read}" for read in module_unresolved]
    return names, unresolved


def env_example_keys() -> Set[str]:
    return set(_EXAMPLE_KEY_RE.findall(ENV_EXAMPLE.read_text(encoding="utf-8")))


class EnvExampleTest(unittest.TestCase):
    def setUp(self):
        self.read, self.unresolved = env_vars_read_by_bot()

    def test_every_env_read_names_its_variable(self):
        self.assertEqual(self.unresolved, [], "env var name not a string literal - this test can't see it")

    def test_every_variable_the_bot_reads_is_in_env_example(self):
        self.assertEqual(self.read - env_example_keys(), set())

    def test_every_variable_in_env_example_is_read_by_the_bot(self):
        self.assertEqual(env_example_keys() - self.read, set())


class ModuleEnvReadsTest(unittest.TestCase):
    """The scanner on small sources, so a blind spot shows up as a failure here."""

    def _reads(self, source: str) -> Tuple[Set[str], List[str]]:
        return _module_env_reads(ast.parse(source))

    def _reads_with_shared(self, source: str, package: str = "") -> Tuple[Set[str], List[str]]:
        helper = 'import os\ndef read(name):\n    return os.getenv(name) or os.getenv(f"{name}_FILE")\n'
        shared = {"utils.secret": _module_helpers(ast.parse(helper))[0]}
        return _module_env_reads(ast.parse(source), shared, package)

    def test_direct_reads(self):
        source = 'import os\nA = os.getenv("A")\nB = os.environ.get("B", "x")\n'
        self.assertEqual(self._reads(source), ({"A", "B"}, []))

    def test_read_through_helper_parameter(self):
        source = 'import os\ndef get(name, default):\n    return os.getenv(name) or default\nX = get("X", 1)\n'
        self.assertEqual(self._reads(source), ({"X"}, []))

    def test_helper_that_appends_to_the_name(self):
        source = 'import os\ndef get(n):\n    return os.getenv(n), os.getenv(f"{n}_FILE")\nget("X")\n'
        self.assertEqual(self._reads(source), ({"X", "X_FILE"}, []))

    def test_read_through_imported_helper(self):
        for source in (
            'from utils.secret import read\nread("X")\n',
            'from utils.secret import read as other\nother("X")\n',
            'from utils import secret\nsecret.read("X")\n',
            'import utils.secret\nutils.secret.read("X")\n',
            'import utils.secret as s\ns.read("X")\n',
        ):
            with self.subTest(source=source):
                self.assertEqual(self._reads_with_shared(source), ({"X", "X_FILE"}, []))

    def test_read_through_relatively_imported_helper(self):
        for source, package in (
            ('from .secret import read\nread("X")\n', "utils"),
            ('from . import secret\nsecret.read("X")\n', "utils"),
            ('from ..utils.secret import read\nread("X")\n', "cs2"),
            ('from .utils import secret\nsecret.read("X")\n', ""),
        ):
            with self.subTest(source=source):
                self.assertEqual(self._reads_with_shared(source, package), ({"X", "X_FILE"}, []))

    def test_same_named_function_that_was_not_imported_is_not_a_read(self):
        source = 'from elsewhere import read\nread("X")\nhandle.read("Y")\n'
        self.assertEqual(self._reads_with_shared(source), (set(), []))

    def test_unresolvable_name_for_an_imported_helper_is_reported(self):
        names, unresolved = self._reads_with_shared("from utils.secret import read\nread(f())\n")
        self.assertEqual(names, set())
        self.assertTrue(unresolved)

    def test_unresolvable_reads_are_reported(self):
        for source in (
            'import os\nNAME = "A"\nA = os.getenv(NAME)\n',
            "import os\ndef get(n):\n    return os.getenv(n)\nget(f())\n",
            'import os\nNAME = "A"\nA = os.getenv(f"{NAME}_FILE")\n',
        ):
            with self.subTest(source=source):
                _, unresolved = self._reads(source)
                self.assertEqual(len(unresolved), 1)


if __name__ == "__main__":
    unittest.main()
