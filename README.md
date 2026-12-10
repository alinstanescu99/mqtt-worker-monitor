# MQTT Worker Monitor

Demo de comunicare worker-to-worker prin MQTT: un cluster cu trei noduri EMQX 5,
un load balancer HAProxy, un server FastAPI care creează utilizatori MQTT
individuali pentru fiecare worker și cinci workeri (`worker-1` ... `worker-5`).
Nu există interfață în browser; serverul și workerii afișează mesajele în
logurile Docker.

## Pornire locală

Necesită Docker Desktop cu Docker Compose.

```powershell
Copy-Item .env.example .env
docker compose up --build
```

Mesajele se rotesc între workeri la fiecare cinci secunde. Verifică starea
clusterului:

```powershell
docker compose exec emqx-1 emqx ctl cluster status
```

Ar trebui să apară toate cele trei noduri în `running_nodes`. Pentru a urmări
mesajele:

```powershell
docker compose logs -f server worker-1 worker-2 worker-3 worker-4 worker-5
```

Portul MQTT este publicat doar pe `127.0.0.1:1883` prin HAProxy. HAProxy
distribuie conexiunile MQTT către nodurile EMQX sănătoase. API-ul de administrare
EMQX este echilibrat intern, dar nu este publicat pe host.

Cele trei noduri folosesc discovery static, un cookie comun și volume de date
separate. EMQX formează un singur cluster; serverul creează utilizatorul MQTT o
singură dată prin API-ul clusterului, iar datele authenticatorului built-in sunt
replicate de EMQX. Un API key identic este bootstrapped pe fiecare nod.

Pentru fiecare worker, serverul generează o parolă aleatoare, stocată persistent
în volumul `server_data`. Credential-urile worker-ilor se transmit doar prin
rețeaua internă Docker.
La pornire, serverul creează sau sincronizează credentialele pentru toți cei
cinci workeri în EMQX. Astfel, toate identitățile sunt disponibile indiferent
care workeri s-au conectat anterior sau pe care nod EMQX sunt redirecționați.
La fiecare cerere de conectare/reconectare, serverul generează o parolă nouă
pentru worker, o înlocuiește în SQLite și o sincronizează în EMQX. Parola veche
nu mai este păstrată ca alternativă.
Endpoint-ul intern de provisionare cere `WORKER_PROVISION_TOKEN`; schimbă și
această valoare în `.env` înainte de a expune serverul.

Valorile din `.env.example`, inclusiv `EMQX_NODE_COOKIE`, sunt exclusiv pentru
demo local. Schimbă-le în `.env` înainte de a expune serviciile în afara mașinii
locale și nu comite fișierul `.env`. Nu expune EMQX Dashboard/API direct pe
internet fără TLS, autentificare și reguli de rețea adecvate.

## Acces la containerul Kali

Helperul [`kali-ssh/`](./kali-ssh/) permite conectarea din Windows la containerul
Docker existent `kali-ssh`, gestionat de proiectul `mg4-telegram-monitor`.
Conexiunea folosește cheia SSH locală și portul `127.0.0.1:2222`; autentificarea
prin parolă este dezactivată. Consultați README-ul folderului pentru PuTTY și
PowerShell.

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
- `load-balancer/haproxy.cfg`: distribuie conexiunile MQTT și API între noduri.
- `docker-compose.yml`: clusterul EMQX, load balancerul, serverul și workerii.
