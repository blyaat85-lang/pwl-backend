# PlayWithoutLimits — Bot + License API

Bundle pret a deployer sur Render (free) + Koyeb (Postgres free) + cron-job.org (keepalive free).

## Files
- `app.py` — Flask API (validation cles, generation, revoke)
- `bot.py` — Discord bot (slash commands /genkey /revoke /checkkey)
- `start.sh` — lance les 2 en parallele
- `requirements.txt` — deps Python
- `render.yaml` — config Render Blueprint (auto-deploy)

## Deploy en 5 etapes (~25 min)

### 1. GitHub
```bash
cd deploy
git init
git add .
git commit -m "init"
# Cree un repo PUBLIC sur github.com (ex: pwl-backend)
git remote add origin https://github.com/<TON_USER>/pwl-backend.git
git push -u origin main
```

### 2. Postgres (Koyeb) — 3 min
1. koyeb.com -> Sign up (GitHub login, pas de CB)
2. Databases -> Create Database -> Postgres -> Free plan
3. Copie le `External Connection String` (postgres://...). Sauve-le.

### 3. Render — 5 min
1. render.com -> Sign up (GitHub login)
2. Dashboard -> **New +** -> **Blueprint**
3. Connecte ton repo pwl-backend
4. Render detecte render.yaml -> Apply
5. Remplis les Environment Variables :
   - `DATABASE_URL` = postgres URL de Koyeb
   - `DISCORD_TOKEN` = ton token bot Discord
   - `GUILD_ID` = ID de ton serveur Discord (clic droit nom serveur -> Copier ID)
   - `BOT_SECRET` = 32 chars random (ex: `python -c "import secrets;print(secrets.token_hex(32))"`)
   - `HMAC_SECRET` = 32 chars random (idem, sera utilise par le client Java)
   - `ADMIN_ROLE_ID` = (optionnel) role admin Discord
6. Click "Apply" -> build (~2 min) -> URL : `https://pwl-api.onrender.com`

### 4. Keepalive — cron-job.org — 2 min
1. cron-job.org -> Sign up email
2. Create cronjob :
   - URL : `https://pwl-api.onrender.com/health`
   - Every 5 minutes -> Save

### 5. Update client Java
Dans `src/installer/fr/wos/installer/Installer.java`, change `_decApi()` pour pointer vers `https://pwl-api.onrender.com`. Rebuild .bat.

## Sanity test
```bash
curl https://pwl-api.onrender.com/health
# -> {"status":"ok","ts":...}
```
Sur Discord : `/genkey user:@toi duree:1jour` -> bot DM une cle.

## Auto-deploy
Push sur `main` -> Render rebuild automatiquement en ~2 min.

## Couts
- Render web service free : 0€
- Koyeb Postgres free : 0€
- cron-job.org free : 0€
- **TOTAL : 0€/mois**

## Logs
- Render Dashboard -> Logs (live tail)
- cron-job.org -> History (last 100 pings + status)
