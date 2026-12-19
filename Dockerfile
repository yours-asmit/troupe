FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg espeak-ng && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY swarm swarm
RUN useradd app && mkdir data && chown app data
USER app
ENV HOST=0.0.0.0 PORT=8080
CMD ["python", "-m", "swarm"]
