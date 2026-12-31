FROM production
USER root
COPY requirements.txt requirements-e2e.txt ./
RUN python -m pip install --no-cache-dir -r requirements-e2e.txt
COPY e2e/*.py ./e2e/
USER appuser
ENTRYPOINT ["python", "-m", "e2e.runner"]
