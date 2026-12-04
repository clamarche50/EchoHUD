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

- A 64-bit Windows or Linux computer, or an Apple Silicon Mac running macOS 14 or later, with a microphone, and an output device. Budget about 16 GB of RAM and 15 GB of free disk for a CPU installation with the default 9B model. Native build caches and the CUDA libraries in the NVIDIA profile can require additional space. Smaller Ollama models reduce memory demand.
- Use a desktop account with internet access for installation. Windows uses WinGet (App Installer). On macOS, accept the Xcode Command Line Tools dialog if prompted. Linux system packages are installed through apt, dnf, or pacman and may request sudo.

## Desktop installer

Install the EchoHUD setup executable on 64-bit Windows, drag the app from the DMG to Applications on Apple Silicon macOS 14+, or install the Debian package on a compatible x86-64 Ubuntu/Debian desktop. Open **EchoHUD** from your applications menu. The installer includes the HUD and a private Python voice backend. First launch unpacks that runtime, checks for a local Ollama service, downloads a verified Ollama runtime if needed, and fetches the selected language and speech models. The HUD shows setup progress. Allow microphone access when prompted. Allow roughly 15 GB for the default configuration and use an internet connection on first launch. Reopen the HUD to retry an interrupted setup. Subsequent launches reuse the local models.

Desktop builds come from the **Desktop installers** workflow artifacts. Publishers can configure the calendar registrations described below when building the installers. Linux desktops need an unlocked Secret Service keyring for connected calendars.

## Terminal installation and startup

From the repository root, run the installer for your OS. It sets up the native build and audio dependencies, uv, Python 3.12, stable Rust with Cargo, Ollama, and Node.js 24 with npm. If your existing Node installation uses another major version, EchoHUD keeps its own copy under `.tools/`. Setup starts Ollama when needed, pulls `qwen3.5:9b`, and preserves your existing EchoHUD configuration.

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

Open `http://127.0.0.1:8765/health` to inspect the backend. A degraded status includes the audio initialization error. Check OS microphone permission and device selection, then restart the backend. During playback, say **stop** on its own to request an interruption. Click **Stop** or say **yes** to confirm. EchoHUD returns to standby and keeps the written response visible. Other speech is ignored.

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

Searches, screen questions, Git inspection and media keys can run immediately. For a command, commit, calendar change or external MCP tool, the HUD shows the proposed action. Choose **Approve** or **Cancel**, or say “yes”, “confirm”, “do it”, “no”, “cancel” or “stop”. Approval applies to one invocation. Requests expire after 90 seconds, or ten minutes when selecting meeting guests. Recognized destructive commands and credential-file requests are blocked before approval.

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

Try "Open a new Chrome tab", "Open example.org in a new window", or "Open the first paper in Chrome" after an arXiv search. Approve the launch in the HUD or by voice. Google Chrome must be installed.

Try “What wind is forecast for Québec City tomorrow?” or “Will it rain in Tokyo on Friday afternoon?” EchoHUD uses [Open-Meteo](https://open-meteo.com/) for worldwide current conditions and forecasts up to 16 days including today. Its public API is [free for non-commercial use](https://open-meteo.com/en/pricing) and works without an account or API key. Forecasts include temperatures, conditions, precipitation chances, wind speed, direction and gusts in the destination’s time zone. Daily summaries report maximum wind and prevailing direction, with noon and evening conditions. Omit the time for current conditions. Specify a city and country or coordinates. If you omit the location, approval allows ipwho.is to estimate it from your public IP and Open-Meteo to receive the coordinates. A VPN can affect the estimate. If Open-Meteo rate-limits forecasts, EchoHUD sends the coordinates to [MET Norway Locationforecast](https://api.met.no/weatherapi/locationforecast/2.0/documentation) and reuses its cached forecast until expiry. The backup reports available forecast samples for up to about 10 days. Gusts and precipitation probabilities depend on regional coverage. MET Norway data are provided under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), with times and units converted for display.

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
| “Make the selected paragraph friendlier.” | After approval, EchoHUD reads the highlighted text in the source app and shows an editable rewrite. Choose **Replace**, **Copy**, or **Cancel**. Replace checks the selection again and pastes via the clipboard. Reading aloud, summarizing, and translating also support selected text. |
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

**Selection and window support.** Leave the source app active with the passage highlighted while asking. Windows uses UI Automation and macOS uses Accessibility for selected text. The source app must expose its selection. On Linux, selection reading uses the primary selection via `wl-paste` or `xclip`. Window placement and focus depend on the desktop session; X11 supports capabilities that Wayland compositors can restrict. Replace leaves the replacement text on the clipboard.

**Legacy Apps Script meeting links.** For an existing Apps Script connection, paste the updated [calendar bridge](scripts/google_calendar.gs) into Apps Script and deploy a new version of the same web app. Authorize the added external-request permission if prompted. The bridge uses Google's Calendar API on your behalf to read the next meeting's conference link. If Google reports that the Calendar API is disabled in your script's Cloud project, enable it there. Older deployments still provide titles and times.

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

