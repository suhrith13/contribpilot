from pathlib import Path

TASKS_DIR = Path(__file__).parent / "tasks"


def load_task(folder: Path) -> dict:
    """A task folder holds issue.md, test_hidden.py and one buggy module."""
    module = next(path for path in folder.rglob("*.py") if path.name != "test_hidden.py")
    return {
        "name": folder.name,
        "path": str(module.relative_to(folder)),
        "code": module.read_text(),
        "issue": (folder / "issue.md").read_text().strip(),
        "test": (folder / "test_hidden.py").read_text(),
    }


TASKS = [load_task(folder) for folder in sorted(TASKS_DIR.iterdir()) if folder.is_dir()]
