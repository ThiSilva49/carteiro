FROM python:3.13-slim
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY carteiro carteiro
RUN pip install --no-cache-dir . && useradd --system carteiro
USER carteiro
EXPOSE 8000
CMD ["python", "-m", "carteiro"]
