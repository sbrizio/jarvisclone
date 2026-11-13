"""Prova di mutazione sui moduli di sicurezza: cambia una condizione alla volta e controlla che un test se ne accorga.

Lavora su copie in una cartella temporanea, mai sui sorgenti. Uso: venv/bin/python tools/mutazione.py [processi] [moduli]
"""
import ast
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGETS = {
    "jarvis/policy/rules.py": ["tests/test_rules.py", "tests/test_ops.py", "tests/test_web.py"],
    "jarvis/policy/confirmations.py": ["tests/test_confirmations.py", "tests/test_web.py", "tests/test_voice_confirm.py"],
    "jarvis/policy/phrases.py": ["tests/test_voice_confirm.py", "tests/test_web.py", "tests/test_confirmations.py"],
    "jarvis/policy/redact.py": ["tests/test_data_filters.py"],
    "jarvis/policy/untrusted.py": ["tests/test_data_filters.py"],
    "jarvis/voice/confirm.py": ["tests/test_voice_confirm.py"],
    "jarvis/shell.py": ["tests/test_shell.py", "tests/test_macchine.py"],
    "jarvis/pcs.py": ["tests/test_pc.py"],
    "jarvis/calls.py": ["tests/test_chiamate.py"],
    "jarvis/house.py": ["tests/test_cervello.py"],
    "jarvis/brain/chat.py": ["tests/test_cervello.py"],
    "jarvis/web/routes_pc.py": ["tests/test_pc.py"],
    "jarvis/web/auth.py": ["tests/test_web.py", "tests/test_devices.py"],
    "jarvis/web/devices.py": ["tests/test_devices.py"],
    "jarvis/brain/deep.py": ["tests/test_deep.py"],
}
COMPARE = {ast.Eq: ast.NotEq, ast.NotEq: ast.Eq, ast.Lt: ast.GtE, ast.GtE: ast.Lt, ast.Gt: ast.LtE, ast.LtE: ast.Gt,
           ast.In: ast.NotIn, ast.NotIn: ast.In, ast.Is: ast.IsNot, ast.IsNot: ast.Is}


def sites(tree):
    """Un punto per ogni condizione, operatore logico, negazione e costante vero/falso."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Compare) and type(node.ops[0]) in COMPARE:
            yield node
        elif isinstance(node, (ast.BoolOp, ast.UnaryOp)) and (isinstance(node, ast.BoolOp) or isinstance(node.op, ast.Not)):
            yield node
        elif isinstance(node, ast.Constant) and isinstance(node.value, bool):
            yield node
        elif isinstance(node, ast.If):
            yield node


def mutate(source: str, index: int) -> tuple[str, int, str]:
    tree = ast.parse(source)
    node = list(sites(tree))[index]
    line = node.lineno
    if isinstance(node, ast.Compare):
        node.ops[0] = COMPARE[type(node.ops[0])]()
        what = "confronto"
    elif isinstance(node, ast.BoolOp):
        node.op = ast.Or() if isinstance(node.op, ast.And) else ast.And()
        what = "and/or"
    elif isinstance(node, ast.UnaryOp):
        node.op, node.operand = ast.UAdd(), ast.Call(ast.Name("bool"), [node.operand], [])
        what = "not"
    elif isinstance(node, ast.If):
        node.test = ast.Constant(False)
        what = "if mai vero"
    else:
        node.value = not node.value
        what = "vero/falso"
    return ast.unparse(tree), line, what


def run(job):
    rel, index, tests = job
    source = (ROOT / rel).read_text()
    text, line, what = mutate(source, index)
    with tempfile.TemporaryDirectory(prefix="mut-", dir="/opt/collaudo") as d:
        work = Path(d) / "r"
        shutil.copytree(ROOT, work, ignore=shutil.ignore_patterns("venv", "models", "voices", ".git", "logs", "state", ".ssh", ".env*", "collaudo", "prova-voci", "graphify-out", "installers", "__pycache__"))
        (work / rel).write_text(text)
        try:
            r = subprocess.run([str(ROOT / "venv/bin/python"), "-m", "pytest", "-q", "-x", "--no-header", "-p", "no:cacheprovider", *tests],
                               cwd=work, capture_output=True, timeout=120)
            killed = r.returncode != 0
        except subprocess.TimeoutExpired:
            killed = True
    return rel, line, what, killed


def main():
    jobs = []
    only = sys.argv[2:]
    for rel, tests in TARGETS.items():
        if only and rel not in only:
            continue
        n = len(list(sites(ast.parse((ROOT / rel).read_text()))))
        jobs += [(rel, i, tests) for i in range(n)]
    killed = 0
    survivors = []
    with ThreadPoolExecutor(int(sys.argv[1]) if len(sys.argv) > 1 else 2) as pool:
        for i, (rel, line, what, dead) in enumerate(pool.map(run, jobs), 1):
            killed += dead
            if not dead:
                survivors.append(f"{rel}:{line} {what}")
                print("SOPRAVVISSUTO", survivors[-1], flush=True)
            if i % 25 == 0:
                print(i, "/", len(jobs), flush=True)
    print(f"uccisi {killed} su {len(jobs)}: {killed * 100 // len(jobs)}%")


if __name__ == "__main__":
    main()
