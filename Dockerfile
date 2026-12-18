# LeDAR web app with its built GRID scouting data.
# Build from a checkout that has the local import in .draft-room (see README, "Host with Docker").
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    LEDAR_HOST=0.0.0.0 \
    PORT=7860 \
    LEDAR_DATA=/app/data \
    LEDAR_STATE=/app/state

RUN useradd --create-home --uid 1000 user \
    && mkdir -p /app/data /app/state \
    && chown user:user /app/data /app/state
WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY --chown=user:user app.py COACHING.md ./
COPY --chown=user:user draft_room ./draft_room
COPY --chown=user:user web ./web
# Read-only scouting data: the imported database and the files built from it. Raw GRID files are not included.
COPY --chown=user:user .draft-room/grid.sqlite3 .draft-room/grid.team-regions.json .draft-room/champions.json \
     .draft-room/grid-scouting.json .draft-room/grid-responses.json .draft-room/grid-role-scouting.json \
     .draft-room/grid-macro-scouting.json .draft-room/grid-draft-model.json \
     .draft-room/grid-rank-weights.json .draft-room/grid-final-rank-weights.json ./data/

USER user
EXPOSE 7860
CMD ["python", "app.py"]
