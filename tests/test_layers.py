"""Each package imports only from itself and the layers below it."""

import ast
from pathlib import Path

import zeitmaschine

PACKAGE_DIR = Path(zeitmaschine.__file__).parent

# Lowest first; a module may import its own package and lower layers.
# player, recorder and web share one: each runs as a process of its own on
# the Pi, and importing another would load what that one needs (pygame,
# OpenCV) where nothing uses it. __init__ imports nothing of the package.
LAYERS = {
    "__init__": 0,
    "core": 0,
    "inputs": 1,
    "pi": 2,
    "player": 3,
    "recorder": 3,
    "web": 3,
    "importers": 4,
    "__main__": 5,
}


def imported_modules(tree: ast.Module) -> list[str]:
    """The zeitmaschine modules a module imports, function-local ones too."""
    names = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            if node.module == "zeitmaschine":
                names += [f"zeitmaschine.{a.name}" for a in node.names]
            else:
                names.append(node.module)
    return [name for name in names if name.startswith("zeitmaschine.")]


def test_each_package_imports_only_itself_and_lower_layers():
    wrong = []
    for path in sorted(PACKAGE_DIR.rglob("*.py")):
        module = path.relative_to(PACKAGE_DIR).with_suffix("").as_posix()
        own = module.split("/")[0]
        if own not in LAYERS:
            wrong.append(f"{module}: package {own} has no layer")
            continue
        for name in imported_modules(ast.parse(path.read_text())):
            other = name.split(".")[1]
            if other != own and not LAYERS.get(other, 99) < LAYERS[own]:
                wrong.append(f"{module} imports {name}")

    assert not wrong
