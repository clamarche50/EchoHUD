# EchoHUD

EchoHUD is a local voice assistant for Windows, Linux, and macOS. Say “Hey Jarvis” or choose **Listen Now** in the system tray. The HUD sits in the bottom-right corner above the taskbar or dock. Click **?** to hide it in the tray. Say the wake word with the microphone unmuted, or choose **Show HUD** from the tray, to bring it back. A floating spectrum follows your microphone and the assistant’s voice. Click the spectrum to see the last five graph steps, their timings, and the latest transcript.

For examples of what to say and how to use the HUD, see the [EchoHUD User Guide (PDF)](output/pdf/EchoHUD-User-Guide.pdf).

## How a turn works

```mermaid
flowchart LR
  Mic[Microphone] --> Wake[openWakeWord + Silero VAD]
  Wake --> STT[faster-whisper]
  STT --> Agent[LangGraph + Ollama]
  Agent --> Gate{Tool needs approval?}
  Gate -->|Yes| Confirm[Voice or HUD approval]
  Gate -->|No| Tools[Built-ins and MCP]
  Confirm -->|Approved| Tools
  Tools --> Agent
  Agent --> TTS[Kokoro ONNX]
  TTS --> Speaker[Speaker]
  Mic --> FFT[32-band FFT]
  TTS --> FFT
  FFT --> WS[FastAPI WebSocket]
  Agent --> WS
  WS <--> HUD[Tauri + Canvas HUD]
```

The backend owns audio, model inference, SQLite conversation checkpoints, and the FTS5 Markdown notebook. The HUD connects to `ws://127.0.0.1:8765/ws`. Speech, conversations, and tool execution run locally. Initial setup downloads dependencies and model weights. arXiv, connected Google or Outlook calendars, a configured CalDAV calendar, and any network-capable MCP server contact their respective services when used.

## Requirements

- A 64-bit Windows or Linux computer, or an Apple Silicon Mac running macOS 14 or later, with a microphone, and an output device. Budget about 16 GB of RAM and 15 GB of free disk for a CPU installation as a conservative setup budget with the default Qwen3.5 2B model. Native build caches and the CUDA libraries in the NVIDIA profile can require additional space. Smaller Ollama models reduce memory demand.
- Use a desktop account with internet access for installation. Windows uses WinGet (App Installer). On macOS, accept the Xcode Command Line Tools dialog if prompted. Linux system packages are installed through apt, dnf, or pacman and may request sudo.

## Desktop installer

Install the EchoHUD setup executable on 64-bit Windows, drag the app from the DMG to Applications on Apple Silicon macOS 14+, or install the Debian package on a compatible x86-64 Ubuntu/Debian desktop. Open **EchoHUD** from your applications menu. The installer includes the HUD and a private Python voice backend. First launch unpacks that runtime, checks for a local Ollama service, downloads a verified Ollama runtime if needed, and fetches the selected language and speech models. The HUD shows setup progress. Allow microphone access when prompted. Allow roughly 15 GB for the default configuration and use an internet connection on first launch. Reopen the HUD to retry an interrupted setup. Subsequent launches reuse the local models.

Desktop builds come from the **Desktop installers** workflow artifacts. Publishers can configure the calendar registrations described below when building the installers. Linux desktops need an unlocked Secret Service keyring for connected calendars.

## Terminal installation and startup

From the repository root, run the installer for your OS. It sets up the native build and audio dependencies, uv, Python 3.12, stable Rust with Cargo, Ollama, and Node.js 24 with npm. If your existing Node installation uses another major version, EchoHUD keeps its own copy under `.tools/`. Setup starts Ollama when needed, pulls `qwen3.5:2b`, and preserves your existing EchoHUD configuration.

**Windows PowerShell**

```powershell
.\scripts\install.ps1
```

**Linux and macOS**

```sh
sh scripts/install.sh
```

After installation, open a fresh terminal so newly installed tools are on PATH. From the repository root, start the backend.

```sh
cd backend
uv run --no-sync python -m echo_backend.main
```

The HUD connects automatically when the local backend is running.


From the repository root in a second terminal, start the HUD with the Node and Rust toolchains selected by setup.

```sh
uv run --no-project --python 3.12 scripts/setup.py hud
```

On NVIDIA systems with a working driver reporting CUDA 12.8 or newer, setup checks PyTorch, CTranslate2, cuBLAS, and cuDNN for GPU transcription. Other machines use the standard profile. Apple Silicon transcribes on CPU; Ollama manages its own acceleration. Rerun setup after upgrading an NVIDIA driver. The backend launch command preserves the selected Python environment.

Allow microphone access when prompted. The first startup downloads the ONNX wake-word feature models. The first spoken turn also downloads the selected Whisper weights and Kokoro model and voices. Subsequent runs reuse the cache. For an offline machine, provision the same model cache and Ollama model before disconnecting. A local CTranslate2 model directory is also a valid `speech.stt_model`.

Choose **Settings > Speech recognition** to switch between faster English-only recognition and multilingual French/English recognition. Saving applies the choice to the next transcription and retains it across restarts. Speech recognition uses multilingual Whisper `large-v3-turbo` by default and detects the language of each request. Its weights take about 1.6 GB to download once. For French-only dictation, set `speech.stt_language: fr` in your user `config.yaml`; use `null` for French and English. Older configurations with the previous `distil-small.en` default switch to Turbo unless a language was explicitly configured. To keep the English-only model, set both `stt_model: distil-small.en` and `stt_language: en` under `speech`.

For names with local spellings, add one name per line to `speech-vocabulary.txt` beside `config.yaml`, saved as UTF-8. For example, add `Gare du Palais` and `Château Frontenac` on separate lines. EchoHUD reads these optional spelling hints on each utterance. Review the two place names in the Maps approval before opening a route.

Open `http://127.0.0.1:8765/health` to inspect the backend. A degraded status includes the audio initialization error. Check OS microphone permission and device selection, then restart the backend.

During playback, click **Stop** or say **stop** to silence this response immediately and hold remaining foreground actions. The written answer can finish in the HUD. Saying **stop talking** silences only the voice. EchoHUD also recognizes **arrête** and **arrête de parler**. Click **Listen** on the HUD or in the tray to give a correction. In the expanded response, **Cancel task** ends remaining foreground work. Completed actions and independently scheduled timers can still have effects.

Local inference defaults to loopback. Setting both `agent.allow_remote_inference: true` and a nonlocal `agent.ollama_base_url` lets the graph send conversation history and tool results to that server. Screen, selection, and Git drafting helpers require loopback.

Expand the HUD to create or switch tasks. **Desktop** retains your existing conversation and notebook. Each new task keeps its own conversation, notes and result cards. Choose **Save draft** to keep an edit across backend restarts. Restored results require a fresh preview before an action. An unsent card edit survives a socket reconnect while the HUD stays open. If another client revised or closed the card, the recovered text stays available to select and copy.

Under **Work bookmarks**, enter a name, a next step and any decision notes. Add an absolute document path, a supplied HTTP(S) URL, `project:name`, `app:name` or `layout:name` on its own line. File search cards also offer **Add file to bookmark**. Saving fingerprints the explicitly selected local documents, up to 32 MiB per file. **Resume** switches to the bookmark’s task, checks the resources and shows what changed. Click an individual **Open** button to request a launch or restore. A dirty Git tree requires review. Web addresses are saved as links. Use **Edit** to revise the bookmark or **Delete** to remove its stored record.

## Settings, storage, and custom wake words

The gear button changes the wake threshold, model, and microphone mute state during the session. Pull a replacement model with `ollama pull MODEL` before selecting it. Edit `config.yaml` for persistent defaults. To locate configuration, model caches, and conversation data, run this in `backend`:

```sh
uv run python -c "from echo_backend.config import CONFIG_DIR, CACHE_DIR, DATA_DIR; print(CONFIG_DIR, CACHE_DIR, DATA_DIR, sep=chr(10))"
```

To change wake words, set `wake_word.model` to a built-in name such as `hey_mycroft`, or the path to a trusted openWakeWord-compatible ONNX classifier. An absolute path or a path beginning with `~` works across launches. The detector receives 16 kHz mono audio and uses openWakeWord’s embedding and mel-spectrogram models. Restart the backend and speak the trained phrase. Raise `threshold` to reduce false wakes, or lower it if the phrase is missed. Set `silence_hangover_sec` to adjust how long a pause ends an utterance.

```yaml
wake_word:
  model: "~/models/workshop-assistant.onnx"
  threshold: 0.55
  vad_threshold: 0.5
  speech_start_timeout_sec: 5.0
  silence_hangover_sec: 1.2
```

After “Hey Jarvis” or **Listen Now**, you have five seconds to start your request. If you stay silent, EchoHUD returns to standby. Adjust `wake_word.speech_start_timeout_sec` in `config.yaml` to change this window. Once you start speaking, `silence_hangover_sec` controls how long a pause ends the request (1.2 seconds by default).

## Tools and confirmations

Each turn gives Qwen up to six tools matched to the request plus the active-window and screen tools. Routine turns use fast generation. Debugging, architecture questions and requests to synthesize documents can enable reasoning. Set `agent.adaptive_thinking: false` to keep fast generation for these requests too.

Paper searches send the topic to arXiv and, if its API is unavailable, to DataCite’s index of arXiv papers. Both return links to the papers. The backup index may omit recent submissions.

After a search, try “Tell me more about the first paper.” EchoHUD fetches the paper’s abstract and authors. You can also give it a title from the results, an arXiv ID or an abstract link. Opening a paper in Chrome asks for approval.

Searches, screen questions, Git inspection and media keys can run immediately. For a command, commit, calendar change or external MCP tool, the HUD shows the proposed action. Choose **Approve** or **Cancel**, or say “yes”, “yes, confirm”, “do it”, “no”, “cancel” or “stop”. With the voice lock on, only your enrolled voice can approve by speaking; anyone can cancel. Approval applies to one invocation. Requests expire after 90 seconds, or ten minutes when selecting meeting guests. Recognized destructive commands and credential-file requests are blocked before approval.

- **Scripts** belong in the `scripts` subdirectory of the per-user configuration directory. The operator installs each script there. A local Docker engine in Linux container mode runs the selected file read-only, without network access, and with a temporary scratch directory. Pre-pull `python:3.12-alpine` for Python, `alpine:3.22` for shell, or `mcr.microsoft.com/powershell:7.4-debian-12` for PowerShell. Script execution has a 60-second timeout.
- **Calendar** defaults to `calendar.ics` in the application data directory. Set `ECHOHUD_ICS_FILE` to another local file, or set `ECHOHUD_CALDAV_URL` to a calendar collection URL. Basic authentication uses `ECHOHUD_CALDAV_USER` and `ECHOHUD_CALDAV_PASSWORD` from the backend process environment. Use HTTPS for a remote calendar.
- **MCP** loads enabled stdio servers from `mcp_servers.json` in the configuration directory. Install trusted server executables locally for offline use. The examples shipped with EchoHUD start disabled. Replace the repository path below with your checkout and restart the backend.

```json
{
  "mcpServers": {
    "git": {
      "enabled": true,
      "command": "mcp-server-git",
      "args": ["--repository", "/path/to/checkout"]
    }
  }
}
```

## Chrome and weather

“Open a Chrome page” and “Open a new Chrome window” launch a blank tab or window directly. Opening a specific site or paper still shows the destination for approval.

Try “Open example.org in a new window” or “Open the first paper in Chrome” after an arXiv search. Google Chrome must be installed.

### Voice dictation

Say “Start dictation” and wait for **Dictating**. Speak across pauses and say **Stop transcribing** to finish. To choose the ending, say “Transcribe my speech until I say blue lantern”. Choose a phrase you will not use in the body. Local recognition produces an editable **Transcription** card. Click **Copy** for the clipboard. During dictation spoken commands are recorded as text.

### Forecasts

Try “What wind is forecast for Québec City tomorrow?” or “Will it rain in Tokyo on Friday afternoon?” EchoHUD uses [Open-Meteo](https://open-meteo.com/) for worldwide current conditions and forecasts up to 16 days including today. Its public API is [free for non-commercial use](https://open-meteo.com/en/pricing) and works without an account or API key. Forecasts include temperatures, conditions, precipitation chances, wind speed, direction and gusts in the destination’s time zone. Daily summaries report maximum wind and prevailing direction, with noon and evening conditions. Omit the time for current conditions. Specify a city and country or coordinates. If you omit the location, approval allows ipwho.is to estimate it from your public IP and Open-Meteo to receive the coordinates. A VPN can affect the estimate. If Open-Meteo rate-limits forecasts, EchoHUD sends the coordinates to [MET Norway Locationforecast](https://api.met.no/weatherapi/locationforecast/2.0/documentation) and reuses its cached forecast until expiry. The backup reports available forecast samples for up to about 10 days. Gusts and precipitation probabilities depend on regional coverage. MET Norway data are provided under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), with times and units converted for display.

## Nearby grocery prices

Say “Find the best deal on beer near me” or “Compare milk and eggs in Québec City.” For a written list, expand the HUD, open **Grocery deals**, enter one item per line and choose **Compare prices**. Include brands or package sizes if they matter. Approve the lookup in the HUD. The list supports up to 20 items.

An empty location uses the same approximate IP location as weather. A city uses its centre. A Canadian postal code uses its three-character postal-area centre. For a more precise 5 km circle, enter coordinates or choose **Use device location** and grant location access. Distances are straight-line distances.

EchoHUD compares branch-specific prices observed during the past seven days in [Open Prices](https://prices.openfoodfacts.net/), a community database from Open Food Facts. Results show the source, date and nearby branch. Comparable packages are ranked by price per litre, kilogram or item. Other packages are ranked by checkout price in a separate group. Coverage depends on local contributions. In Québec, matches from [Bidou’s weekly flyers](https://bidou.store/flux/rabais-qc.xml) appear as provincial leads with their publication dates.

For additional live Maxi prices, set `ECHOHUD_REEF_API_KEY` in the backend process environment before launching EchoHUD. This optional provider uses account credits. The approval shows the maximum for a search. EchoHUD checks up to three Maxi branches within the radius and uses their listed non-member shelf prices. [Maxi pricing API and account terms](https://reefapi.com/maxi-api)

In Québec the keyless search also checks current public flyers for nearby Maxi, Provigo, Super C and Walmart branches. It shows the branch address and distance, the advertised price, its expiry and the product source. A chain flyer can differ from the price or stock at a particular branch. [Circulaires Québec](https://www.circulairesquebec.com/) · [All The Places branch data](https://www.alltheplaces.xyz/)

For missing items, EchoHUD can send the item names and search area to Exa and list flyer pages to check. You can also say “Search the web for…” on other topics. After approval, the local model summarizes the retrieved excerpts and the HUD lists the sources. Public web search is keyless and rate-limited. [Exa search service](https://exa.ai/mcp)

## Desktop and developer workflows

The response panel opens when EchoHUD answers. Short replies have more reading space. Longer replies wrap, expand the HUD and then scroll within the panel. Click the spectrum to collapse it. Action buttons apply to the specific result shown above them.

| Ask EchoHUD | What happens |
|---|---|
| “What’s the CPU usage of my PC?” / “Show all system stats.” | Samples CPU usage on the PC. The overview shows CPU, memory, available GPU readings, disk usage for the home volume, cumulative network traffic, battery and uptime in the HUD. Ask again for a new snapshot. |
| “Pin Château Frontenac in Québec City on Google Maps.” | After approval, opens the place in Chrome. Choose **Get directions** on the HUD card to route there, or **Copy Maps link** to share the location. A full address or coordinates helps distinguish places with similar names. |
| “Give me walking directions from Gare du Palais to Château Frontenac.” | Opens the route in Google Maps after approval. Omit the starting point to let Maps use your location or ask for a starting point. Choose a route, then **Send to phone** in Maps and select your device. For a pin, right-click the Chrome tab and choose **Send to your devices**. Sign in with the same Google account on both devices. [Maps directions sharing](https://support.google.com/maps/answer/7101463) · [Chrome tab sharing](https://support.google.com/chrome/answer/10051760) |
| “Look at my screen and explain this error.” | Captures the monitor containing the active window, scales the image to at most 1280 pixels on its longest side and sends it to local Ollama. The conversation keeps the description. Ask for the primary display to select it instead. On macOS, grant screen-recording permission. Linux support depends on the desktop session. |
| “Pause the music.” / “Minimize this window.” | Sends a media key, or shows the target window for approval before changing it. |
| “Find the definition of calculate in Website.” | Searches the registered repository. Python definitions use the AST. You can also ask for a regex search or a file listing. |
| “Review my staged changes in Website.” | Shows the patch in the HUD and drafts a commit subject. Ask to commit to review the staged filenames and message before approving. |
| “Make the selected paragraph friendlier.” | After approval, EchoHUD reads a verifiable selection and shows an editable rewrite. **Replace** checks the original control, selection range and text again. **Copy** copies the draft. If the selection cannot be verified, paste the intended text into the HUD. |
| “Find the PDF in Downloads with invoice in its name from yesterday.” | Searches Downloads, Documents or Desktop and their subfolders. Up to five recent matches include **Show in folder** and, for supported documents, **Open**. The date uses file creation time when available and modification time otherwise. |
| “Put my browser on the left and Notepad on the right.” | Tiles two visible windows on the primary display. Ask for visible window titles to resolve ambiguous matches. “Save my window layout as Writing” records positions locally. “Restore my Writing layout” repositions matching open windows. |
| “Remind me Friday at 3 PM to submit my timesheet.” | Saves a dated reminder locally. The running backend announces it and offers **Done** or **Snooze 10 min** in the HUD. Overdue reminders appear on the next launch. “List my reminders” includes snoozed items. |
| “Get my next meeting ready.” | Finds the next timed calendar entry, looks for notes containing its title and offers **Open meeting link** for a recognized conferencing URL. |
| “Group the screenshots in Downloads by month.” | Shows the exact moves for matching filenames in that folder. Choose **Approve moves** or **Cancel**. **Undo** restores unchanged files if the original names are free. You can also ask to undo the last batch after a restart. Monthly groups use the file’s modification date. |
| “Explain this selected traceback.” | Reads the highlighted error after approval and identifies the failing operation, likely cause, and a diagnostic check. The explanation is available to copy. |
| “Run the tests for my Website project.” | Shows the configured command for approval, runs it in the repository, displays output and reports failures. Checks have a five-minute limit. |
| “Draft a pull request description for Website.” | Compares committed branch changes to the merge base, creates an editable draft and offers **Copy draft**. Verification lists a check only when it ran on the same clean commit during this session. |
| “Open my Website workspace.” | Opens the configured editor, terminal and document paths or HTTPS links. If a saved layout is configured, EchoHUD also restores matching windows. |

**Project setup.** EchoHUD has a built-in profile when launched from a source installation. For other repositories, copy the commented `projects` example from [config.example.yaml](config.example.yaml) into your user `config.yaml`, set the project directory and commands, and restart the backend. Each command is a list containing the executable followed by its arguments. Configure commands you trust. The default editor is VS Code's `code` launcher. On Linux the default terminal launcher is `x-terminal-emulator`. Set `editor` and `terminal` to suit your desktop. The optional `layout` value names a layout saved by voice.

**Selection and window support.** Highlight the passage and invoke EchoHUD from the source application. On Windows, EchoHUD can pin the range of a native Edit or RichEdit control before transcription and read that control through UI Automation after approval. The HUD and tray can retain a pre-focus source for four seconds. If that information is missing or expires, use the wake word from the source or supply the text in the HUD. Other editor types, macOS and Linux currently use the manual text fallback. Window placement and focus depend on the desktop session and its permissions.

**Legacy Apps Script meeting links.** For an existing Apps Script connection, paste the updated [calendar bridge](scripts/google_calendar.gs) into Apps Script and deploy a new version of the same web app. Authorize the added external-request permission if prompted. The bridge uses Google's Calendar API on your behalf to read the next meeting's conference link. If Google reports that the Calendar API is disabled in your script's Cloud project, enable it there. Older deployments still provide titles and times.

### Documents, routines and action receipts

Open the workspace drawer and expand **Documents and routines**. Select up to eight local text, Markdown, CSV or PDF files by pasting one full path per line. The selection belongs to the active task. Use **Show task selection** to inspect the sources, aliases, decisions, vocabulary and watches saved with it.

- **Compare two documents** shows anchored differences. **Check requirements** accepts filenames or literal values, one per line. An image-only PDF is marked **OCR needed**.
- **Draft concise and warmer versions** generates two editable alternatives with local Ollama. Enter exact phrases to preserve. Review the differences before saving a new version. Numeric values, dates and links are checked when you adopt it.
- **Preview a document pack** displays the actual files for approval. The saved folder contains the copies and a SHA-256 manifest. After a successful compare, checklist or pack, choose **Save routine** or **Save pack routine** to rehearse it later against a fresh selection.
- **Watch selected files** creates an expiring watch while this task is active. Changes appear in a card. Check **Announce watch updates when EchoHUD is idle** for a short voice notification. The card records the last check after downtime.
- **Show action receipts** displays document exports, file-move outcomes and registered project jobs. Review a file before retrying a partial move or undoing it. Cancel background jobs by job ID.
- **Edit task speech vocabulary** saves spellings used during multilingual dictation. Choose the multilingual recognizer in Settings for French speech. The optional `speech.tts_french_voice` setting selects the French Kokoro voice.

## Undo, “this”, memory and voice routines

- **Undo.** Say “undo that” or “annule ça” to reverse the last request: clipboard writes, notes, timers, reminders, media keys, minimized windows, restored layouts, organized files and a just-made commit (`git reset --soft`, only if nothing else was committed). EchoHUD lists what it will reverse and asks first. Actions stay undoable for 24 hours.
- **Plan cards.** “Open the Website project, then restore my Writing layout and start a 25 minute timer” appears as one checklist. Untick steps to skip them, or tick **Ask before each step**. Steps marked *needs approval* or *not undoable* say so up front.
- **“This.”** “Translate this”, “summarize this” or “what's this error?” use, in order: your selected text, a HUD result shown in the last two minutes, the screen around your mouse pointer, what you copied, then the active window's title. The HUD shows **Using: …** so you can see what was read.
- **Memory.** “Remember that the staging server is blue-7” stores a fact; “what do you remember about me?” lists them; “forget that …” removes them. When you mention something durable in passing (“Dana is my manager”), a **Remember this?** card asks first. Up to five relevant facts are given to the model with each request. Edit or delete them under **Settings → Memory**.
- **Voice routines.** After a request, say “save that as Start my day”. Edit the card: add `{project=Website}` placeholders, alternative phrases separated by `|`, or a trigger such as `time 08:30`, `app Teams.exe`, `monitors 2` or `wifi Office`. Saying the phrase (“start my day with project Blog”) or a trigger shows the plan card; nothing runs until you approve. Routines are stored as `routines.yaml` in the configuration directory.
- **Follow-up.** After a spoken reply, EchoHUD listens for about six seconds without the wake word (`voice.follow_up_sec`).

### Privacy

**Settings → Privacy** has one switch per feature and **Pause everything** (also in the tray menu), which stops all background sampling, follow-up listening, Recall, Moments and routine triggers.

- **Desktop Recall** (off by default) keeps an encrypted history of focused window titles for up to 7 days (configurable), so you can ask “what was the PDF I read Tuesday afternoon?”. Password managers, private browsing and sign-in windows are never recorded. The key lives in the OS keyring; **Delete Recall history** removes the rows and the key. Recall stores titles, not screenshots or text.
- **Moments** are occasional cards (at most three an hour): a meeting about to start with matching notes, a failed project check, “where was I?” after a long break, or low battery before a meeting. **Less like this** halves how often each kind appears.
- **Voice lock.** Choose **Record my voice**, read the text shown for about 20 seconds, then turn on the lock. The voice print is stored in the OS keyring. A rejected spoken approval falls back to the **Approve** button.
- **Delete all assistant data** removes Recall history, remembered facts, the undo journal and the voice print.

Memory and Recall search use the local Ollama embedding model `agent.embedding_model` (default `embeddinggemma`, pulled by the installer). Without it EchoHUD falls back to keyword matching. Tool routing stays keyword-based unless you set `agent.embedding_routing: true`. With the default chat model, embeddings made tool choice slightly worse on the frozen evaluation.

## Connect Google Calendar or Outlook

You can connect either provider or both. EchoHUD shows the appointment title, start and end in your computer’s local time zone, and each destination calendar. **Approve** writes to each listed calendar. **Deny** or a timeout cancels the request. The receipt reports each provider separately. EchoHUD remembers confirmed writes by destination, title, and start/end instants across restarts. An uncertain destination stays blocked. Check the actual calendar, then run `uv run --no-sync python -m echo_backend.calendar_accounts reconcile REFERENCE present` (or `absent`) from the backend directory. After verifying absence, repeat the approved request to retry that destination.

Google Calendar displays each appointment in your selected primary time zone. If an appointment approved for 2:00 PM Eastern Time appears at 11:00 AM Pacific Time, select your city under **Settings → General → Time zone → Primary time zone** to see the local hour. The setting also applies to existing appointments. [Google Calendar time zone help](https://support.google.com/calendar/answer/37064)

### Calendar setup

To schedule a video meeting, connect the organizer's calendar with browser sign-in and say, for example, “Schedule a Teams meeting called Design review tomorrow from 2 to 2:30 PM and invite sam@example.com.” For Google Calendar, ask for a Google Meet. EchoHUD shows the organizer, times and email addresses before approval. It creates one event on the selected calendar and requests a video link. You can leave out guests to reserve a meeting link for yourself. The Outlook calendar must support Teams for Business. If Google is still generating the link, open the saved event to find it.

Open **Settings → Calendars** and select **Connect Google Calendar** or **Connect Outlook**. Choose the account and approve calendar access in your default browser, then return to the HUD. EchoHUD reads events from your primary Google calendar or default Microsoft cloud calendar and writes approved appointments there. Disconnect from the same settings panel. An organization may require administrator consent. Access is refreshed locally through your operating system keyring. Revoking access at the provider requires connecting again.

The terminal installation offers the same Settings buttons. From `backend`, you can also run `uv run --no-sync python -m echo_backend.calendar_accounts connect google` or `connect outlook` to start the same browser flow.

In the meeting approval panel, enter an email and select **+**, or use **Browse contacts** to select from the organizer's Google contacts or default Outlook contacts folder. Use **Load more** for another page. Remove guests with **×** before approving. Existing connections may need a new browser sign-in to grant read-only contacts access. Manual entry works without this permission.

**Publisher and source-build configuration.** Enable the Google Calendar API and Google People API in your Google Cloud project, configure the OAuth consent screen, and create a **Desktop app** OAuth client. Google uses an ephemeral loopback callback and the `calendar.events.owned`, `contacts.readonly` and email scopes to display the connected account. For Microsoft, register a **Mobile and desktop applications** public client with redirect URI `http://localhost/callback`, delegated Microsoft Graph `Calendars.ReadWrite`, `Contacts.Read` and offline access. Enable personal and work/school accounts if both are supported by your registration. Desktop public clients use PKCE. Use Google's installed-app client values here; keep confidential web-app credentials out of desktop builds. Public registration and verification are publisher responsibilities. [Google desktop registration](https://developers.google.com/identity/protocols/oauth2/native-app) · [Microsoft desktop registration](https://learn.microsoft.com/en-us/entra/identity-platform/scenario-desktop-app-registration)

For a source installation or to override a packaged registration, place the following in `calendar_clients.json` beside your per-user `config.yaml`, using your registered values:

```json
{
  "google": { "client_id": "YOUR_DESKTOP_CLIENT_ID", "client_secret": "YOUR_DESKTOP_CLIENT_SECRET" },
  "outlook": { "client_id": "YOUR_PUBLIC_APPLICATION_ID" }
}
```

The backend also accepts `ECHOHUD_GOOGLE_CLIENT_ID`, `ECHOHUD_GOOGLE_CLIENT_SECRET`, and `ECHOHUD_OUTLOOK_CLIENT_ID` as environment overrides. The desktop build embeds those **desktop client registration** values for end users. Refresh tokens are created separately on each user's machine. The workflow reads the two IDs from repository variables and the Google desktop client value from an Actions secret. Builds without registration values support local calendars and per-user registration configuration.

### Existing Apps Script and classic Outlook connections

Existing connections keep working. To set up these optional connectors, run the commands below from `backend` after installing or rerunning the terminal installer. Connections are picked up on the next request. Pairing credentials are stored in your operating system's keyring. Linux requires a running desktop keyring such as Secret Service.

#### Apps Script bridge

1. In your Google account, [create an Apps Script project](https://script.google.com/home/projects/create) and replace the contents of Code.gs with [EchoHUD’s calendar script](scripts/google_calendar.gs).
2. Save Code.gs, select the `setup` function, click **Run**, and grant calendar access. The script uses the built-in CalendarApp service. Copy the new pairing key from the execution log into the local EchoHUD connection prompt. Running `setup` again replaces the previous key. If a key is shared or appears in a screenshot, run `setup` again and reconnect EchoHUD with the new key.
3. Choose **Deploy → New deployment → Web app**. Choose **Execute as me** and **Who has access: Anyone**, then copy the deployment URL ending in `/exec`. EchoHUD authenticates its requests with the pairing key. If updating an existing deployment, choose **Deploy → Manage deployments → Edit → New version → Deploy** to keep its URL. Some Workspace administrators restrict this deployment setting. Listing returns up to 30 events within the next year.
4. Run `uv run --no-sync python -m echo_backend.calendar_accounts connect-legacy google`. Enter the URL and pairing key at the prompts. The command checks the connection and displays the primary calendar address.

#### Classic Outlook folder picker

On Windows, open **classic Outlook**, sign in, and check that the desired calendar is visible and writable. Run `uv run --no-sync python -m echo_backend.calendar_accounts connect-legacy outlook` and select the calendar folder in Outlook's picker. EchoHUD saves to that folder; Outlook handles server synchronization. This integration requires classic Outlook’s desktop automation interface. New Outlook and Outlook on the web do not expose that interface.

### Manage connections

Run `uv run --no-sync python -m echo_backend.calendar_accounts status` to list destinations. Use `disconnect google` or `disconnect outlook` in place of `status` to unlink a provider locally. To revoke browser-authorized access at the provider, remove EchoHUD in your Google or Microsoft account permissions. For a legacy Apps Script connection, you can also archive its web app deployment.

While accounts are connected, calendar creation and listing use those accounts. With no accounts connected, EchoHUD uses the existing CalDAV or local ICS configuration. Linking an account applies to new approved requests. Existing appointments stay in their original calendar.

## Development and packaging

The backend schema lives in `backend/src/echo_backend/protocol.py` and its TypeScript mirror in `frontend/src/ws_client.ts`. The HUD connects to `/ws?agent_state=1` to receive thinking, tool progress, completion and response events alongside the original state, activity and audio messages. The original `/ws` endpoint keeps its existing event set. Reconnecting restores the current state and any pending approval.

When EchoHUD needs clarification, it can show a question with suggested answers. Select a suggestion or type a correction and click **Send**, or choose **Reply by voice**. Your reply continues the same conversation. **Cancel** dismisses the question.

The HUD waits silently for approval. During a voice request, **Transcribing** means Whisper is converting speech to text. **Thinking** means EchoHUD is waiting for the model, and **Reasoning** appears when the model streams reasoning tokens. The mirrored equalizer follows the microphone while listening and the playback stream while EchoHUD speaks. Select the equalizer to inspect the execution trace. The animations respect the system’s reduced-motion preference.

```sh
cd backend
uv sync --locked --dev
uv run ruff check .
uv run mypy src
uv run pytest
```

```sh
cd frontend
npm ci
npm run build
npm run tauri build
```

Tauri writes the platform bundle under `frontend/src-tauri/target/release/bundle`. The plain Tauri build contains the HUD for separately managed backends. To build the install-and-open edition, run `python scripts/stage_desktop.py` at the repository root with uv on PATH, then `npm run tauri build -- --config src-tauri/tauri.desktop.conf.json --bundles nsis` in `frontend` (use `dmg` on macOS or `deb` on Linux). Build on each target OS. `scripts/check_desktop.py` extracts the payload into a fresh directory and checks native imports with the bundled interpreter. Publisher signing credentials are needed for trusted public releases. Test microphone permissions, keyring access and provider consent on clean machines before publishing. The CI workflow checks the backend, builds the web assets, and type-checks the native shell on Windows, Linux, and macOS. Tests use synthetic audio and isolated test devices and models, so CI requires no microphone, Ollama server, or model downloads.

## License

EchoHUD source code is distributed under the Apache License, Version 2.0. Model weights and third-party software retain their upstream licenses. [License text](LICENSE)

