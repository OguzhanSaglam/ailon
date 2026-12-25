FROM python:3.13-slim
RUN pip install --no-cache-dir fastapi "uvicorn[standard]"
COPY services/mock-llm/server.py /app/server.py
WORKDIR /app
USER 65534
CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "9900"]
