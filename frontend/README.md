# Frontend

Svelte 5 web interface for the LFNP DAQ system. SvelteKit with runes
(`$state`, `$props`, `$derived`), DaisyUI 5, and Tailwind CSS 4.

## Pages

| Route | Access | Description |
|---|---|---|
| `/` | Public (data needs login) | Overview dashboard. Sensor charts, on-going scans, power supplies, recent runs, system health, disk usage. Refreshes scans every 5 s and system/sensor data every 30 s. |
| `/scans` | Login | Paginated run table (20/page), label search with 300 ms debounce, New Scan modal, per-row play/stop/redo/delete. |
| `/scans/[id]` | Login | One run: Monitor, Log, Edit, and Download tabs. |
| `/hardware` | Login | CAEN power-supply and digitizer tables with create/edit/delete, digitizer Test, and Scan Connected Digitizers. |
| `/detectors` | Login | Detector list with a live state badge, create/edit/delete. |
| `/detectors/[id]` | Login | Configure HV/LV channels and their standby/working setpoints; Control tab polls live values and applies Standby, Working, or Power Off. |
| `/sensors` | Public | Select a sensor and attributes, optional time range, and chart the history. |
| `/help` | Public | The user guide rendered from Markdown. |
| `/profile` | Login | Own account information and password change. |
| `/settings` | Admin | Configure up to six Overview sensor charts. |
| `/admin` | Admin | User management: add, edit, reset password, delete. |

### Scan detail tabs

- **Monitor** — DB status, live FSM state, current point, WebSocket status, live
  power samples and digitizer waveforms, start/stop/pause/resume/delete, and a
  **Manage points** modal with resume and redo.
- **Log** — the run's `daq.log`.
- **Edit** — run label/comments, configuration as a form or raw JSON, and the
  voltage-points editor.
- **Download** — file list with sizes, individual downloads, and the run ZIP.

### New Scan form

- **Form / JSON** toggle.
- **Load config from existing run** dropdown to repeat a previous scan.
- **HV Scan** or **Digitizer Scan**.
- HV fields: wait time, sample interval, samples per point, end voltage, power
  supply, and voltage points (slot, channel, voltage).
- Digitizer fields: digitizer, trigger mode, trigger frequency, sampling
  frequency, number of triggers, record length, post-trigger size, DC offset,
  channels, and TR0 settings (threshold, DC offset, edge, presets).
- Board-specific options come from `$lib/digitizer.ts`.

## Library modules

| File | Purpose |
|---|---|
| `src/lib/api.ts` | Axios instance with `PUBLIC_API_URL`/`PUBLIC_API_PORT`, JWT header injection, and 401/403 handling. |
| `src/lib/auth.ts` | Token store, login/logout, user info, `isLoggedIn`, initials. |
| `src/lib/digitizer.ts` | DT5742/DT5743 sampling frequencies, channel counts, DC-offset and TR0 conversions, presets. |
| `src/lib/apiError.ts` | Formats FastAPI error responses for toasts. |
| `src/lib/toast.ts` | Toast store and helpers. |
| `src/lib/components/LoginButton.svelte` | Login modal and account dropdown. |
| `src/lib/components/ToastContainer.svelte` | Renders toasts. |
| `src/lib/components/LiveWaveformChart.svelte` | Live digitizer waveform chart. |
| `src/lib/content/guide/*.md` | Canonical user guide pages, used by `/help` and GitHub Pages. |
| `src/lib/content/guide.ts` | Help page order, titles, and Markdown imports. |
| `src/lib/components/HelpArticle.svelte` | Renders one guide page with `marked`. |

## Permissions

- **Anonymous** can view Overview, Scans, Sensors, and Help. Protected API calls
  show a warning toast and return no data.
- **Users** can create and control scans, download data, manage hardware, and
  configure and operate detectors.
- **Admins** additionally see Settings and Admin in the avatar menu. The pages
  also redirect non-admins to Overview.

## Development

```bash
pnpm install
pnpm run dev --host
```

Runs on port 5173 with hot-reload. The backend must be reachable at
`PUBLIC_API_URL:PUBLIC_API_PORT`.

Useful checks:

```bash
pnpm run check
pnpm run lint
pnpm run format
```

## Production

```bash
pnpm build
pnpm run preview
```

`@sveltejs/adapter-node` produces a Node server in `build/`.

## Docker

- `Dockerfile` — multi-stage production build served by `node build` on port
  3000.
- `Dockerfile.dev` — dev server with hot-reload on port 5173, running as the
  host `UID`/`GID`.

```bash
docker compose --profile dev up frontend-dev
docker compose --profile prod up frontend-prod
```

The build context is `./frontend`, which is why the user guide lives under
`src/lib/content/` rather than in a top-level `docs/` folder.

## Environment

These are public (browser-visible) variables, read through
`$env/dynamic/public`:

| Variable | Description |
|---|---|
| `PUBLIC_API_URL` | Backend base URL, e.g. `http://localhost`. |
| `PUBLIC_API_PORT` | Backend port, e.g. `8000`. |

The API base is `${PUBLIC_API_URL}:${PUBLIC_API_PORT}`. WebSocket URLs are built
from the same host.

## Help page and GitHub Pages

The guide is split into pages under `$lib/content/guide/`. `guide.ts` defines
their order and titles, imports each file with `?raw`, and the `/help` layout
renders the navigation. `/help` shows `index.md`; `/help/<slug>` shows the
matching page. Cross-page links are written as `page.md` and mapped to
`/help/page` by `HelpArticle.svelte`.

The guide is the single source of truth. The workflow in
`.github/workflows/pages.yml` copies the same files into `docs/guide/` and
deploys them with Jekyll when they reach `main`; `jekyll-relative-links` turns
the `page.md` links into `page.html` there.

Screenshot placeholders in the guide name the expected file under
`static/help-assets/`. Add the image there and replace the placeholder with
`![Description](../help-assets/name.png)`; the relative path works both in the
app and on the Pages site.
