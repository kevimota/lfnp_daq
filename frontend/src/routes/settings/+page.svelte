<script lang="ts">
  import { onMount } from 'svelte';
  import { Settings as SettingsIcon, Save, Plus, Trash2 } from '@lucide/svelte';
  import { auth, userInfo } from '$lib/auth';
  import api from '$lib/api';
  import { toast } from '$lib/toast';
  import { formatApiError } from '$lib/apiError';
  import { goto } from '$app/navigation';
  import { resolve } from '$app/paths';

  interface SensorInfo {
    name: string;
    attributes: string[];
  }

  interface ChartConfig {
    sensor: string;
    attribute: string;
    unit: string;
  }

  const MAX_CHARTS = 6;

  let sensors: SensorInfo[] = $state([]);
  let charts: ChartConfig[] = $state([]);
  let loading = $state(true);
  let saving = $state(false);

  let notif = $state({
    smtp_host: '',
    smtp_port: 587,
    smtp_user: '',
    smtp_password: '',
    smtp_from: '',
    use_tls: true,
    smtp_password_set: false
  });
  let savingNotif = $state(false);
  let testRecipient = $state('');
  let sendingTest = $state(false);

  let telegram = $state({ bot_token: '', bot_token_set: false });
  let savingTelegram = $state(false);

  async function loadTelegram() {
    const { data } = await api.get('/settings/telegram');
    telegram = { bot_token: '', bot_token_set: !!data.bot_token_set };
  }

  async function saveTelegram() {
    savingTelegram = true;
    try {
      const { data } = await api.put('/settings/telegram', { bot_token: telegram.bot_token });
      telegram = { bot_token: '', bot_token_set: !!data.bot_token_set };
      toast.success('Telegram settings saved');
    } catch {
      toast.error('Failed to save Telegram settings');
    } finally {
      savingTelegram = false;
    }
  }

  async function loadNotifications() {
    const { data } = await api.get('/settings/notifications');
    notif = {
      smtp_host: data.smtp_host ?? '',
      smtp_port: data.smtp_port ?? 587,
      smtp_user: data.smtp_user ?? '',
      smtp_password: '',
      smtp_from: data.smtp_from ?? '',
      use_tls: data.use_tls ?? true,
      smtp_password_set: !!data.smtp_password_set
    };
  }

  async function saveNotifications() {
    savingNotif = true;
    try {
      const { data } = await api.put('/settings/notifications', {
        smtp_host: notif.smtp_host,
        smtp_port: Number(notif.smtp_port) || 587,
        smtp_user: notif.smtp_user,
        smtp_password: notif.smtp_password,
        smtp_from: notif.smtp_from,
        use_tls: notif.use_tls
      });
      notif = { ...notif, smtp_password: '', smtp_password_set: !!data.smtp_password_set };
      toast.success('Notification settings saved');
      return true;
    } catch {
      toast.error('Failed to save notification settings');
      return false;
    } finally {
      savingNotif = false;
    }
  }

  async function sendTestEmail() {
    if (!testRecipient.trim()) {
      toast.error('Enter an email address to send the test to');
      return;
    }
    // The DAQ reads the stored settings, so save the form first.
    if (!(await saveNotifications())) return;
    sendingTest = true;
    try {
      await api.post('/settings/notifications/test', { email: testRecipient.trim() });
      toast.success(`Test email sent to ${testRecipient.trim()}`);
    } catch (err) {
      toast.error(formatApiError(err, 'Failed to send test email'));
    } finally {
      sendingTest = false;
    }
  }

  onMount(async () => {
    await auth.init();
    if (!$userInfo?.is_superuser) {
      toast.error('Only admins can access settings');
      goto(resolve('/'));
      return;
    }
    try {
      const { data: sensorData } = await api.get('/sensor/names');
      sensors = sensorData;
      const { data: settingsData } = await api.get('/settings', { params: { key: 'overview_sensors' } });
      const raw = settingsData['overview_sensors'];
      if (Array.isArray(raw)) {
        charts = raw.map((c: any) => ({ sensor: c.sensor ?? '', attribute: c.attribute ?? '', unit: c.unit ?? '' }));
      }
      await loadNotifications();
      await loadTelegram();
      testRecipient = $userInfo?.email ?? '';
    } catch {}
    loading = false;
  });

  function sensorAttributes(sensorName: string): string[] {
    return sensors.find(s => s.name === sensorName)?.attributes ?? [];
  }

  function addChart() {
    if (charts.length >= MAX_CHARTS) {
      toast.error(`Maximum ${MAX_CHARTS} charts allowed`);
      return;
    }
    charts = [...charts, { sensor: '', attribute: '', unit: '' }];
  }

  function removeChart(i: number) {
    charts = charts.filter((_, idx) => idx !== i);
  }

  function onSensorChange(i: number, sensorName: string) {
    const attrs = sensorAttributes(sensorName);
    charts[i] = { sensor: sensorName, attribute: attrs[0] ?? '', unit: charts[i].unit };
    charts = charts;
  }

  function onAttributeChange(i: number, attr: string) {
    charts[i] = { ...charts[i], attribute: attr };
    charts = charts;
  }

  function onUnitChange(i: number, unit: string) {
    charts[i] = { ...charts[i], unit };
    charts = charts;
  }

  async function save() {
    for (const c of charts) {
      if (!c.sensor || !c.attribute) {
        toast.error('Each chart must have a sensor and attribute selected');
        return;
      }
    }
    saving = true;
    try {
      await api.put('/settings/overview_sensors', charts);
      toast.success('Settings saved');
    } catch {
      toast.error('Failed to save settings');
    } finally {
      saving = false;
    }
  }
</script>

<h1 class="w-fit uppercase text-4xl my-2 p-2 bg-neutral">
  <strong><SettingsIcon class="size-7 inline-block me-2" />Settings</strong>
</h1>

<div class="card bg-base-200 mt-4">
  <div class="card-body">
    <h2 class="card-title text-lg">Overview Charts</h2>
    <p class="text-sm text-base-content/60 mb-2">Configure up to {MAX_CHARTS} charts to display on the Overview page. Each chart shows one attribute from a sensor.</p>

    {#if loading}
      <div class="flex justify-center py-8">
        <span class="loading loading-spinner loading-lg"></span>
      </div>
    {:else if sensors.length === 0}
      <p class="text-base-content/50 py-4">No sensors available. Add sensor data first.</p>
    {:else}
      <div class="overflow-x-auto">
        <table class="table">
          <thead>
            <tr>
              <th>Sensor</th>
              <th>Attribute</th>
              <th>Unit</th>
              <th class="w-16"></th>
            </tr>
          </thead>
          <tbody>
            {#each charts as chart, i}
              <tr>
                <td>
                  <select class="select select-bordered select-sm w-full" value={chart.sensor} onchange={(e) => onSensorChange(i, (e.target as HTMLSelectElement).value)}>
                    <option value="">— Select —</option>
                    {#each sensors as s}
                      <option value={s.name}>{s.name}</option>
                    {/each}
                  </select>
                </td>
                <td>
                  <select class="select select-bordered select-sm w-full" value={chart.attribute} onchange={(e) => onAttributeChange(i, (e.target as HTMLSelectElement).value)}
                    disabled={!chart.sensor}>
                    {#if chart.sensor}
                      {#each sensorAttributes(chart.sensor) as attr}
                        <option value={attr}>{attr}</option>
                      {/each}
                    {:else}
                      <option value="">Select a sensor first</option>
                    {/if}
                  </select>
                </td>
                <td>
                  <input type="text" class="input input-bordered input-sm w-full" placeholder="e.g. °C" value={chart.unit} oninput={(e) => onUnitChange(i, (e.target as HTMLInputElement).value)} />
                </td>
                <td>
                  <button class="btn btn-ghost btn-sm text-error" onclick={() => removeChart(i)}>
                    <Trash2 class="size-4" />
                  </button>
                </td>
              </tr>
            {/each}
          </tbody>
        </table>
      </div>

      <button class="btn btn-outline btn-sm mt-2" onclick={addChart} disabled={charts.length >= MAX_CHARTS}>
        <Plus class="size-4" />
        Add chart
      </button>

      <div class="card-actions justify-end mt-4">
        <button class="btn btn-primary" onclick={save} disabled={saving || loading || charts.length === 0}>
          {#if saving}
            <span class="loading loading-spinner loading-sm"></span>
          {/if}
          <Save class="size-4" />
          Save
        </button>
      </div>
    {/if}
  </div>
</div>

<div class="card bg-base-200 mt-4">
  <div class="card-body">
    <h2 class="card-title text-lg">Email notifications (SMTP)</h2>
    <p class="text-sm text-base-content/60 mb-2">
      Used by the DAQ for experiment alerts (trips, stale sensors, disk space, calibration proposals). Leave SMTP host empty to disable email.
    </p>

    <div class="flex flex-col gap-4">
      <label class="form-control flex flex-col">
        <span class="label-text">SMTP host</span>
        <input class="input input-bordered" placeholder="smtp.example.com" bind:value={notif.smtp_host} />
      </label>
      <label class="form-control flex flex-col">
        <span class="label-text">SMTP port</span>
        <input type="number" class="input input-bordered" bind:value={notif.smtp_port} />
      </label>
      <label class="form-control flex flex-col">
        <span class="label-text">SMTP user</span>
        <input class="input input-bordered" placeholder="daq@example.com" bind:value={notif.smtp_user} />
      </label>
      <label class="form-control flex flex-col">
        <span class="label-text">SMTP password</span>
        <input
          type="password"
          class="input input-bordered"
          placeholder={notif.smtp_password_set ? 'Stored — leave blank to keep' : 'Not set'}
          bind:value={notif.smtp_password}
        />
      </label>
      <label class="form-control flex flex-col">
        <span class="label-text">From address</span>
        <input class="input input-bordered" placeholder="Defaults to SMTP user" bind:value={notif.smtp_from} />
      </label>
      <label class="form-control flex flex-col">
        <span class="label-text">STARTTLS</span>
        <input type="checkbox" class="toggle toggle-sm mt-1" bind:checked={notif.use_tls} />
      </label>
      <label class="form-control flex flex-col">
        <span class="label-text">Test recipient email</span>
        <input type="email" class="input input-bordered" placeholder="you@example.com" bind:value={testRecipient} />
        <span class="text-xs text-base-content/60 mt-1">“Save and send test” saves these settings first, then sends a test alert via the DAQ.</span>
      </label>
      <div class="flex justify-end gap-2">
        <button class="btn btn-outline" onclick={sendTestEmail} disabled={sendingTest || savingNotif || loading}>
          {#if sendingTest}
            <span class="loading loading-spinner loading-sm"></span>
          {/if}
          Save and send test email
        </button>
        <button class="btn btn-primary" onclick={saveNotifications} disabled={savingNotif || loading}>
          {#if savingNotif}
            <span class="loading loading-spinner loading-sm"></span>
          {/if}
          <Save class="size-4" />
          Save
        </button>
      </div>
    </div>
  </div>
</div>

<div class="card bg-base-200 mt-4">
  <div class="card-body">
    <h2 class="card-title text-lg">Telegram alerts</h2>
    <p class="text-sm text-base-content/60 mb-2">
      Bot used by the DAQ to post experiment alerts to a Telegram group. Create the bot with
      <code>@BotFather</code>, add it to the group, then set the group's chat ID on each experiment
      (Experiments → experiment → Members tab) — owners, editors, and admins can change it there.
    </p>

    <div class="flex flex-col gap-4">
      <label class="form-control flex flex-col">
        <span class="label-text">Bot token</span>
        <input
          type="password"
          class="input input-bordered font-mono"
          placeholder={telegram.bot_token_set ? 'Stored — leave blank to keep' : 'Paste token from @BotFather'}
          bind:value={telegram.bot_token}
        />
      </label>
      <button class="btn btn-primary self-end" onclick={saveTelegram} disabled={savingTelegram || loading}>
        {#if savingTelegram}
          <span class="loading loading-spinner loading-sm"></span>
        {/if}
        <Save class="size-4" />
        Save
      </button>
    </div>
  </div>
</div>
