FROM python:3.12-slim

WORKDIR /app

# GIF/video-to-sticker conversion used by /kang needs the ffmpeg executable.
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Include the optional standalone flip tracker; it is NOT started with the main bot.\nCOPY bot.py bestpick_engine.py pot_predictor.py flip_tracker.py .

ENV PORT=8000

CMD ["python", "bot.py"]
