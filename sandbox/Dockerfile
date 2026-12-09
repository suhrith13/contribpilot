# syntax=docker/dockerfile:1
FROM python:3.12-slim
WORKDIR /repo
COPY . /repo
RUN pip install --no-cache-dir --upgrade pip pytest && python - <<'EOF'
import glob, pathlib, subprocess, sys, tomllib

def pip(*args):
    return subprocess.call([sys.executable, "-m", "pip", "install", "--no-cache-dir", *args]) == 0

pyproject = pathlib.Path("pyproject.toml")
data = tomllib.loads(pyproject.read_text()) if pyproject.exists() else {}
extras = list(data.get("project", {}).get("optional-dependencies", {}))
if pyproject.exists():
    pip("-e", f".[{','.join(extras)}]") if extras else pip("-e", ".")
for group in data.get("dependency-groups", {}):
    pip("--group", group)
for requirements in glob.glob("requirements*.txt") + glob.glob("requirements/*.txt"):
    pip("-r", requirements)
EOF
CMD ["python", "-m", "pytest", "-q", "-x"]
