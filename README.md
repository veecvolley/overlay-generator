# Overlay Generator — Volley 

FastAPI + UI responsive pour piloter un overlay FFmpeg (drawtext textfile=... reload=1).  
Champs : identités, service en cours, scores live, sets gagnés, time-outs, fautes, historique set par set, etc.
Actions : `next_set`, `reset_set`, `reset_match`, `swap_teams`, `set_serving`. Écriture atomique.

## Démarrage (Docker)
```bash
docker compose up --build -d
# UI: http://localhost:8000
```
Montez votre dossier overlay réel dans `./overlay` (bind du compose).

## Démarrage (venv)
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
export OVERLAY_DIR="/chemin/vers/votre/overlay"
# export APP_PIN="1234"  # optionnel
uvicorn main:app --host 0.0.0.0 --port 8000
```

## FFmpeg (exemple)
```
drawtext=textfile=/overlay/a_name.txt:reload=1:fontcolor=white:fontsize=48
```
