# gymtv: the wall TV follows the gym (gymtv/power.py, README.md). Build context: tv/
#   docker build -t gymtv:m3 tv     (deploy/compose.yaml does this)
FROM python:3.12-slim
# adb, from Debian: the only thing beyond the standard library
RUN apt-get update && apt-get install -y --no-install-recommends adb && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY gymtv ./gymtv
# adb's own server on another port than the usual 5037, so it never meets an adb someone runs on the box
ENV PYTHONUNBUFFERED=1 ANDROID_ADB_SERVER_PORT=5038
USER 1000:1000
ENTRYPOINT ["python3", "-m", "gymtv.power"]
