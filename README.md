# Claude su Android → Tailscale → Qdrant (Docker)

Guida e configurazione per usare **Claude dal telefono Android** che parla con un
**Qdrant in Docker** sul tuo server di casa, il tutto dentro la rete privata
**Tailscale**. Niente porte aperte su Internet, niente reverse proxy pubblici.

---

## Architettura

```
┌──────────────────────────┐         Tailscale (rete privata)        ┌─────────────────────────────┐
│   ANDROID (telefono)      │  <───────────────────────────────────> │   SERVER DI CASA            │
│                           │           MagicDNS + HTTPS              │                             │
│  • App Tailscale          │                                        │  • Tailscale                │
│  • Termux                 │        https://server.ts.net/sse       │  • Docker + docker compose  │
│  • Claude Code (CLI)      │  ───────────────────────────────────►  │      ├─ mcp-qdrant  (SSE)   │
│      └─ MCP client ────────┘                                        │      └─ qdrant      (REST)  │
└──────────────────────────┘                                         └─────────────────────────────┘
```

Punti chiave:

- Il **telefono** parla **solo** con il server MCP (`mcp-qdrant`) via Tailscale.
- `mcp-qdrant` gira sul server e parla con **Qdrant** sulla rete interna di Docker.
- Gli **embedding** sono calcolati sul server (più potente del telefono).
- Qdrant **non** è mai esposto direttamente al telefono né a Internet.

> **Perché questa scelta?** Con Tailscale la connessione è una mesh *privata*.
> L'app mobile ufficiale di Claude (claude.ai) usa i *connettori* MCP: sono i
> server di Anthropic a raggiungere l'endpoint, quindi servirebbe un URL
> pubblico (es. Tailscale **Funnel** + OAuth) — non basta una tailnet privata.
> Con **Claude Code in Termux** invece è il telefono stesso a connettersi,
> perciò tutto può restare dentro Tailscale. Vedi in fondo la variante con l'app.

---

## Prerequisiti

- Un **server sempre acceso** (mini-PC, NAS, homelab, VPS) con Docker.
- Un **account Tailscale** (gratuito per uso personale).
- Un telefono **Android**.
- Un account/abbonamento **Claude** oppure una **API key** Anthropic per Claude Code.

---

## Parte 1 — Server: Tailscale + Qdrant + MCP

### 1.1 Installa Tailscale sul server

```bash
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up
```

Segui il link per autenticarti. Poi abilita **MagicDNS** dalla
[admin console Tailscale](https://login.tailscale.com/admin/dns) così avrai un
nome tipo `server.tuo-tailnet.ts.net` invece dell'IP `100.x.y.z`.

Verifica il nome del server:

```bash
tailscale status
tailscale cert    # (opzionale) mostra il dominio ts.net del nodo
```

### 1.2 Avvia lo stack Docker

```bash
git clone <questo-repo> && cd <questo-repo>
cp .env.example .env
# genera una chiave forte e mettila in .env:
openssl rand -hex 32
$EDITOR .env          # incolla la chiave in QDRANT_API_KEY

docker compose up -d
docker compose logs -f mcp-qdrant   # attendi "Uvicorn running on http://0.0.0.0:8000"
```

Il primo avvio di `mcp-qdrant` scarica il modello di embedding (~90 MB): è
normale che ci metta un minuto. La cache è persistente (volume `fastembed_cache`).

### 1.3 Pubblica SOLO il server MCP sulla tailnet

Le porte in `docker-compose.yml` sono legate a `127.0.0.1`, quindi non sono
raggiungibili da fuori. Usa `tailscale serve` per esporre la porta 8000 **solo**
ai dispositivi della tua tailnet, con HTTPS automatico:

```bash
sudo tailscale serve --bg 8000
tailscale serve status
```

Dovresti vedere qualcosa tipo:

```
https://server.tuo-tailnet.ts.net/  →  http://127.0.0.1:8000
```

L'endpoint MCP per il telefono sarà quindi:

```
https://server.tuo-tailnet.ts.net/sse
```

> Vuoi esporre anche la dashboard di Qdrant alla tailnet? Puoi fare
> `sudo tailscale serve --bg --set-path /qdrant 6333`, ma **non è necessario**
> per questo setup e amplia la superficie: lascialo interno se non ti serve.

---

## Parte 2 — Android: Tailscale + Termux + Claude Code

### 2.1 Tailscale sul telefono

1. Installa l'app **Tailscale** dal Play Store.
2. Accedi con lo **stesso account** del server.
3. Verifica che il telefono veda il server: nell'app dovrebbe comparire
   `server` con il suo IP `100.x.y.z`.

### 2.2 Termux + Claude Code

Installa **Termux** (consigliato da [F-Droid](https://f-droid.org/packages/com.termux/),
la versione del Play Store è vecchia). Poi:

```bash
pkg update && pkg upgrade
pkg install nodejs git
npm install -g @anthropic-ai/claude-code
claude        # primo avvio: fai il login (browser) o imposta ANTHROPIC_API_KEY
```

### 2.3 Collega Claude Code a Qdrant via MCP

Con il telefono connesso a Tailscale, aggiungi il server MCP:

```bash
claude mcp add --transport sse qdrant https://server.tuo-tailnet.ts.net/sse
claude mcp list        # deve mostrare "qdrant" come connesso
```

In alternativa puoi copiare `mcp-qdrant.json` (in questo repo) come `.mcp.json`
nella cartella del progetto, sostituendo l'URL col tuo MagicDNS name.

### 2.4 Prova

Dentro `claude`, il server `qdrant` espone due strumenti:

- `qdrant-store` — salva un'informazione (viene generato l'embedding e salvato).
- `qdrant-find`  — cerca per similarità semantica.

Prova a chiedere: *"salva in memoria che il mio progetto usa PostgreSQL 16"* e
poi in una sessione successiva *"cosa avevo salvato sul database?"*. Se risponde
correttamente, il giro Android → Tailscale → MCP → Qdrant funziona. 🎉

---

## Verifica rapida / troubleshooting

Dal telefono (in Termux), con Tailscale attivo:

```bash
# raggiungibilità di rete
ping -c1 server
# endpoint MCP (deve rispondere, non "connection refused")
curl -sI https://server.tuo-tailnet.ts.net/sse
```

| Sintomo | Causa probabile | Rimedio |
|---|---|---|
| `connection refused` / timeout | `tailscale serve` non attivo o telefono non in tailnet | `tailscale serve status` sul server; riapri l'app Tailscale sul telefono |
| MCP "failed to connect" | URL o path errati | l'URL deve finire in `/sse` |
| Qdrant 401/403 nei log | `QDRANT_API_KEY` diverso tra i due servizi | la chiave in `.env` è condivisa da entrambi: `docker compose up -d` di nuovo |
| Primo `qdrant-store` lentissimo | download del modello di embedding | normale solo la prima volta (poi in cache) |
| Certificato HTTPS non valido | MagicDNS/cert non pronti | `sudo tailscale cert` sul server; assicurati che MagicDNS sia ON |

Log utili sul server:

```bash
docker compose logs -f mcp-qdrant
docker compose logs -f qdrant
```

---

## Sicurezza

- La `QDRANT_API_KEY` sta **solo** in `.env` (già in `.gitignore`): non committarla.
- Qdrant e il server MCP ascoltano su `127.0.0.1`; l'unico accesso esterno è
  via Tailscale (`tailscale serve`), quindi ristretto ai tuoi dispositivi.
- Vuoi restringere ancora di più *quali* nodi Tailscale possono raggiungere il
  server MCP? Usa le [ACL di Tailscale](https://tailscale.com/kb/1018/acls).

---

## Variante: app ufficiale Claude (claude.ai) invece di Termux

Se preferisci l'**app mobile Claude** con un **connettore** MCP, la tailnet
privata **non basta**: sono i server di Anthropic a chiamare l'endpoint, che
quindi deve essere pubblico e in HTTPS. In quel caso:

1. Esponi il server MCP con **Tailscale Funnel** (non `serve`):
   ```bash
   sudo tailscale funnel --bg 8000
   ```
   Ottieni un URL pubblico `https://server.tuo-tailnet.ts.net/`.
2. **Aggiungi autenticazione** davanti all'MCP (OAuth / token): Funnel è
   *pubblico su Internet*, quindi senza auth chiunque conosca l'URL può scrivere
   nella tua memoria Qdrant.
3. In claude.ai → Impostazioni → Connettori, aggiungi l'URL `/sse` come
   connettore personalizzato.

**Raccomandazione:** se l'obiettivo è restare privati (ed è il motivo per cui usi
Tailscale), preferisci la strada **Termux + Claude Code** della Parte 2.
