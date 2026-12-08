# MQTT Worker Monitor

Demo de comunicare worker-to-worker prin MQTT: EMQX 5, un server FastAPI care
creează utilizatori MQTT individuali pentru fiecare worker și un dashboard web
care afișează publish-urile și permite trimiterea de mesaje. Compose pornește un
broker, serverul și cinci workeri (`worker-1` ... `worker-5`).

## Pornire locală

Necesită Docker Desktop cu Docker Compose.

```powershell
Copy-Item .env.example .env
docker compose up --build
```

Deschide dashboard-ul la <http://localhost:8000>. Mesajele se rotesc între
workeri la fiecare cinci secunde; poți trimite și manual din interfață.
Dashboard-ul EMQX este la <http://localhost:18083>, portul MQTT la `localhost:1883`.
Porturile publicate în Compose sunt legate doar de `127.0.0.1`.

Serverul administrează autentificarea EMQX prin API-ul de administrare. La
prima pornire configurează un authenticator cu built-in database și generează
o parolă aleatoare per worker, stocată persistent în volumul `server_data`.
Credential-urile worker-ilor se transmit doar prin rețeaua internă Docker.
Endpoint-ul intern de provisionare cere `WORKER_PROVISION_TOKEN`; schimbă și
această valoare în `.env` înainte de a expune serverul.

Valorile din `.env.example` sunt exclusiv pentru demo local. Schimbă parolele
în `.env` înainte de a expune serviciile în afara mașinii locale și nu comite
fișierul `.env`. Nu expune EMQX Dashboard/API direct pe internet fără TLS,
autentificare și reguli de rețea adecvate.

## Teste

```powershell
python -m pip install -r server/requirements.txt pytest
python -m pytest
```

Testele unitare verifică alocarea repetabilă a credential-urilor, respingerea
worker-ilor necunoscuți și păstrarea mesajelor în jurnal. Workflow-ul GitHub
Actions rulează aceleași teste la push și pull request.

## Structură

- `server/`: API de control, provisionare EMQX, stocare evenimente și dashboard.
- `worker/`: client MQTT cu autentificare unică și mesaje către următorul worker.
- `emqx/`: configurarea built-in authentication.
- `docker-compose.yml`: broker, server și cinci servicii worker.
