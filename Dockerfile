# Hugging Face Space (Docker SDK, free CPU). Serves the judge console on $PORT (7860) over HTTPS.
FROM python:3.11-slim

RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

RUN useradd -m -u 1000 user
USER user
ENV HOME=/home/user PATH=/home/user/.local/bin:$PATH PYTHONUNBUFFERED=1 PYTHONIOENCODING=utf-8 \
    PORT=7860 INTRUDER_PUBLIC=1 YOLO_CONFIG_DIR=/home/user/.config/Ultralytics
WORKDIR /home/user/app

COPY --chown=user requirements-cloud.txt .
RUN pip install --no-cache-dir torch torchvision --index-url https://download.pytorch.org/whl/cpu \
    && pip install --no-cache-dir -r requirements-cloud.txt

COPY --chown=user . .

EXPOSE 7860
# Secrets (GROQ_API_KEY, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, ADMIN_KEY, PAIR_KEY) come from the Space settings.
CMD ["python", "-u", "demo.py", "--public", "--no-browser", "--model", "yolov8n.pt", "--target-fps", "4", \
     "--max-cameras", "3", "--out", "/tmp/demo_out", \
     "--source", "thief_window_31379.mp4", "--source", "NORMAL_workers_hallway_23696.mp4"]
