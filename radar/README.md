# Radar de citações · Fran de Campos

Robô que, toda segunda-feira, procura na internet quem citou **Francis de Campos Pereira** (e variações) e avisa no Slack. As citações ficam num painel com filtros e histórico.

## Como funciona

1. **`scan.py`** busca as variações do seu nome em Google Notícias, Bing, Bing Notícias, DuckDuckGo, Reddit, Hacker News, OpenAlex e Crossref (artigos acadêmicos). Com chaves opcionais, também busca em Brave Search, Google (SerpAPI) e YouTube.
2. Cada resultado passa por um filtro:
   - **Termos fortes** (por exemplo "Francis de Campos Pereira", "Fran de Campos", "frandecampos") contam sempre.
   - **Termos fracos** ("Fran Campos", "Francis Pereira", "FDC"…) só contam se o texto também tiver um termo de contexto (studio2high, cannabis, social media, Florianópolis…).
   - **Homônimos** conhecidos (o jogador de futebol, o cineasta espanhol, o professor da USC…) são descartados.
   - Cada citação é classificada como: cita você, cita a studio2high, seu perfil/post ou cadastro de empresa. O tom fica como *atenção*, *positivo* ou *neutro*.
3. O que é novo entra em `data/mentions.json` e vai para o Slack.
4. **`index.html`** é o painel. Você marca o que já leu (fica salvo no navegador).

Para ajustar nomes, contexto ou homônimos, edite `config.json`.

## Configuração (uma vez só)

### 1. Slack
1. Acesse https://api.slack.com/apps → **Create New App** → *From scratch* → escolha seu workspace.
2. **Incoming Webhooks** → ative → **Add New Webhook to Workspace** → escolha o canal (por exemplo `#radar-fran`).
3. Copie a URL `https://hooks.slack.com/services/...`.
4. No GitHub: repositório → **Settings → Secrets and variables → Actions → New repository secret**, com nome `SLACK_WEBHOOK_URL` e a URL como valor.

### 2. Rodar
- O robô roda sozinho toda segunda às 08h47 (horário de Brasília).
- Para rodar agora: aba **Actions → Radar de citações (semanal) → Run workflow**.
- O agendamento só funciona com o workflow na branch padrão do repositório.

### 3. Painel
Ative o GitHub Pages (Settings → Pages) e abra `/radar/`. Ou rode localmente:
```bash
cd radar && python3 -m http.server 8000
```
e abra http://localhost:8000. Opcional: crie a variável `RADAR_PAINEL_URL` (Settings → Variables) com o link do painel, para ele aparecer no aviso do Slack.

### 4. Opcional: buscas mais completas
| Secret | Serviço | Custo |
|---|---|---|
| `BRAVE_API_KEY` | Brave Search API | tem plano grátis |
| `SERPAPI_KEY` | Google via SerpAPI | 100 buscas/mês grátis, depois pago |
| `YOUTUBE_API_KEY` | YouTube Data API v3 | grátis (Google Cloud) |

## Limites
- Instagram, TikTok, LinkedIn e Facebook bloqueiam robôs. Posts dessas redes só aparecem quando os buscadores os indexam.
- As menções do Academia.edu são exclusivas para assinantes Premium. O robô só pega o que aparece nos buscadores.
- O que fica em grupos fechados, stories ou mensagens privadas não é alcançável.
