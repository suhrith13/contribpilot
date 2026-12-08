FROM python:3.12-slim
WORKDIR /repo
COPY . /repo
RUN pip install --no-cache-dir pytest \
 && (pip install --no-cache-dir -e ".[test]" || pip install --no-cache-dir -e ".[dev]" || pip install --no-cache-dir -e . || true) \
 && (for file in requirements*.txt requirements/*.txt; do [ -f "$file" ] && pip install --no-cache-dir -r "$file" || true; done)
CMD ["python", "-m", "pytest", "-q", "-x"]
