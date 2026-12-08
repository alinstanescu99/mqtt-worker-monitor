# MQTT Worker Monitor

Demo de comunicare worker-to-worker prin MQTT: EMQX 5, un server FastAPI care
creează utilizatori MQTT individuali pentru fiecare worker și cinci workeri
(`worker-1` ... `worker-5`). Nu există interfață în browser; serverul și workerii
afișează mesajele în logurile Docker.

## Pornire locală

Necesită Docker Desktop cu Docker Compose.

```powershell
Copy-Item .env.example .env
docker compose up --build
```

Mesajele se rotesc între workeri la fiecare cinci secunde. Pentru a le urmări:

```powershell
docker compose logs -f server worker-1 worker-2 worker-3 worker-4 worker-5
```

Portul MQTT este publicat doar pe `127.0.0.1:1883`; interfața de administrare
EMQX rămâne accesibilă doar din rețeaua Docker.

Compose configurează un API key EMQX la bootstrap; serverul îl folosește pentru
API-ul de administrare și creează la prima pornire un authenticator cu built-in
database. Pentru fiecare worker generează o parolă aleatoare, stocată persistent
în volumul `server_data`. Credential-urile worker-ilor se transmit doar prin
rețeaua internă Docker.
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
worker-ilor necunoscuți și disponibilitatea endpoint-ului de sănătate fără UI.
Workflow-ul GitHub
Actions rulează aceleași teste la push și pull request.

## Structură

- `server/`: API intern de provisionare EMQX și jurnalizarea mesajelor.
- `worker/`: client MQTT cu autentificare unică și mesaje către următorul worker.
- `docker-compose.yml`: broker, server și cinci servicii worker.
