"""The hand-written Alembic baseline plus later add_column revisions must create exactly the tables and columns declared in app/models.py
(static check by AST, so it runs without a database)."""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _models():
    out = {}
    for node in ast.parse((ROOT / "app" / "models.py").read_text()).body:
        if isinstance(node, ast.ClassDef):
            name, cols = None, set()
            for st in node.body:
                if isinstance(st, ast.Assign) and getattr(st.targets[0], "id", None) == "__tablename__":
                    name = st.value.value
                if isinstance(st, ast.AnnAssign) and isinstance(st.target, ast.Name):
                    cols.add(st.target.id)
            if name:
                out[name] = cols
    return out


def _migration():
    out = {}
    trees = [ast.parse(p.read_text()) for p in sorted((ROOT / "alembic" / "versions").glob("0*.py"))]
    for call in (c for t in trees for c in ast.walk(t)):
        if isinstance(call, ast.Call) and getattr(call.func, "attr", None) == "create_table":
            cols = set()
            for a in call.args[1:]:
                if isinstance(a, ast.Call):
                    f = getattr(a.func, "attr", None) or getattr(a.func, "id", None)
                    if f in ("Column", "ts"):
                        cols.add(a.args[0].value)
                    elif f == "fk_user":
                        cols.add(a.args[0].value if a.args else "user_id")
            out[call.args[0].value] = cols
    # later revisions: add_column("table", sa.Column("name", ...))
    for path in sorted((ROOT / "alembic" / "versions").glob("0*.py")):
        if path.name == "0001_initial.py":
            continue
        for call in ast.walk(ast.parse(path.read_text())):
            if isinstance(call, ast.Call) and getattr(call.func, "attr", None) == "add_column":
                out[call.args[0].value].add(call.args[1].args[0].value)
    return out


def test_baseline_matches_models():
    models, mig = _models(), _migration()
    assert set(models) == set(mig)
    for table, cols in models.items():
        assert cols == mig[table], table
