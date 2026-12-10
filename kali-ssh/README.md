# Kali SSH client

Helper pentru conectarea de pe Windows la containerul Docker existent
`kali-ssh`. Conexiunea SSH este publicata local pe `127.0.0.1:2222`; containerul
foloseste reteaua bridge Docker pentru acces outbound la internet.

Containerul este gestionat de proiectul `mg4-telegram-monitor`. Acest helper
nu il recreeaza, redenumeste sau sterge; il porneste daca este oprit si apoi
deschide sesiunea SSH.

## Conectare din PowerShell

Necesita Docker Desktop si OpenSSH Client pe Windows. Cheia SSH existenta este
`$HOME\.ssh\kali-docker`; poti furniza alta cale cu parametrul `-IdentityFile`.

Din radacina acestui repository ruleaza:

```powershell
.\kali-ssh\Connect-Kali.ps1
```

Sau conecteaza-te direct:

```powershell
ssh -i "$HOME\.ssh\kali-docker" -p 2222 dev@127.0.0.1
```

Utilizatorul din container este `dev`, cu acces `sudo`. SSH nu accepta
autentificare prin parola.

## Conectare din PuTTY

1. Deschide cheia OpenSSH `kali-docker` in PuTTYgen si salveaz-o ca `.ppk`.
2. In PuTTY seteaza Host `127.0.0.1`, Port `2222`, tipul conexiunii `SSH`.
3. La Connection → Data seteaza Auto-login username `dev`.
4. La Connection → SSH → Auth → Credentials selecteaza fisierul `.ppk`.
5. Apasa Open si verifica amprenta host-ului la prima conectare.

## Verificare internet

In sesiunea SSH:

```bash
curl -I --max-time 10 https://www.kali.org/
```

Portul SSH este legat doar la loopback, deci nu este expus direct pe LAN sau
internet.

Nu include chei private sau credentiale in Git. Cheia privata ramane pe laptop;
in container este instalata doar cheia publica.
