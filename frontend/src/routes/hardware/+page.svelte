<script lang="ts">
  import { onMount } from 'svelte';
  import { Plus, Pencil, Trash2, ArrowLeft, Zap } from '@lucide/svelte';
  import api from '$lib/api';
  import { toast } from '$lib/toast';
  import { formatApiError } from '$lib/apiError';

  interface PowerSupply {
    id: number;
    name: string;
    system_type: number;
    link_type: number;
    arg: string;
    username: string;
  }

  let supplies: PowerSupply[] = $state([]);
  let showNewModal = $state(false);
  let showEditModal = $state(false);
  let creating = $state(false);
  let updating = $state(false);

  const systemTypes = [
    { value: 0, label: 'SY1527' }, { value: 1, label: 'SY2527' },
    { value: 2, label: 'SY4527' }, { value: 3, label: 'SY5527' },
    { value: 4, label: 'N568' }, { value: 5, label: 'V65XX' },
    { value: 6, label: 'N1470' }, { value: 7, label: 'V8100' },
    { value: 8, label: 'N568E' }, { value: 9, label: 'DT55XX' },
    { value: 10, label: 'FTK' }, { value: 11, label: 'DT55XXE' },
    { value: 12, label: 'N1068' }, { value: 13, label: 'SMARTHV' },
    { value: 14, label: 'NGPS' }, { value: 15, label: 'N1168' },
    { value: 16, label: 'R6060' },
  ];

  const linkTypes = [
    { value: 0, label: 'TCPIP' }, { value: 1, label: 'RS232' },
    { value: 2, label: 'CAENET' }, { value: 3, label: 'USB' },
    { value: 4, label: 'OPTLINK' }, { value: 5, label: 'USB_VCP' },
    { value: 6, label: 'USB3' }, { value: 7, label: 'A4818' },
  ];

  function typeLabel(value: number, types: { value: number; label: string }[]) {
    return types.find(t => t.value === value)?.label ?? String(value);
  }

  let newPS = $state({
    name: '',
    system_type: 0,
    link_type: 0,
    arg: '',
    username: '',
    password: '',
  });

  async function fetchSupplies() {
    try {
      const { data } = await api.get('/hardware/caen-ps');
      supplies = data;
    } catch {}
  }

  async function createPS() {
    creating = true;
    try {
      await api.post('/hardware/caen-ps', newPS);
      showNewModal = false;
      await fetchSupplies();
      resetForm();
    } catch (err: any) {
      toast.error(err.response?.data?.detail || 'Failed to create power supply');
    } finally {
      creating = false;
    }
  }

  let editPS = $state({
    id: 0,
    name: '',
    system_type: 0,
    link_type: 0,
    arg: '',
    username: '',
    password: '',
  });

  function openEditModal(ps: PowerSupply) {
    editPS = { ...ps, password: '' };
    showEditModal = true;
  }

  async function updatePS() {
    updating = true;
    try {
      const payload: Record<string, unknown> = {
        name: editPS.name,
        system_type: editPS.system_type,
        link_type: editPS.link_type,
        arg: editPS.arg,
        username: editPS.username,
      };
      if (editPS.password !== '') payload.password = editPS.password;
      await api.put(`/hardware/caen-ps/${editPS.id}`, payload);
      showEditModal = false;
      await fetchSupplies();
    } catch (err: any) {
      toast.error(err.response?.data?.detail || 'Failed to update power supply');
    } finally {
      updating = false;
    }
  }

  async function deletePS(ps: PowerSupply) {
    if (!confirm(`Delete power supply "${ps.name}"?`)) return;
    try {
      await api.delete(`/hardware/caen-ps/${ps.id}`);
      toast.success(`Power supply "${ps.name}" deleted`);
      await fetchSupplies();
    } catch (err: any) {
      toast.error(formatApiError(err, 'Failed to delete power supply'));
    }
  }

  function resetForm() {
    newPS = { name: '', system_type: 0, link_type: 0, arg: '', username: '', password: '' };
  }

  // ── Digitizers ────────────────────────────────────────────────

  interface Digitizer {
    id: number;
    name: string;
    board_model: number;
    link: number;
    connection_type: number;
    arg: string;
    conet_node: number;
    vme_base_address: number;
    comment: string;
  }

  const boardModels = [
    { value: 18, label: 'DT5742' }, { value: 27, label: 'DT5743' },
    { value: 19, label: 'N6742' }, { value: 28, label: 'N6743' },
    { value: 20, label: 'V1742' }, { value: 29, label: 'V1743' },
  ];

  const digitizerConnTypes = [
    { value: 0, label: 'USB' },
    { value: 1, label: 'OPTICAL_LINK' },
    { value: 5, label: 'USB_A4818' },
    { value: 6, label: 'ETH_V4718' },
    { value: 7, label: 'USB_V4718' },
  ];

  let digitizers: Digitizer[] = $state([]);
  let showNewDigitizerModal = $state(false);
  let showEditDigitizerModal = $state(false);
  let creatingDigitizer = $state(false);
  let updatingDigitizer = $state(false);
  let testingDigitizerId: number | null = $state(null);
  let resettingDigitizerId: number | null = $state(null);
  let showScanDigitizerModal = $state(false);
  let scanningDigitizers = $state(false);
  let scannedDevices: { link: string; model_name: string; serial_number: number }[] = $state([]);

  let newDigitizer = $state({
    name: '',
    board_model: 18,
    link: 0,
    connection_type: 0,
    arg: '0',
    conet_node: 0,
    vme_base_address: 0,
    comment: '',
  });

  let editDigitizer = $state({
    id: 0,
    name: '',
    board_model: 18,
    link: 0,
    connection_type: 0,
    arg: '0',
    conet_node: 0,
    vme_base_address: 0,
    comment: '',
  });

  onMount(async () => {
    await Promise.all([fetchSupplies(), fetchDigitizers(), fetchBridges()]);
  });

  async function fetchDigitizers() {
    try {
      const { data } = await api.get('/hardware/caen-digitizers');
      digitizers = data;
    } catch {}
  }

  function resetDigitizerForm() {
    newDigitizer = {
      name: '', board_model: 18, link: 0, connection_type: 0, arg: '0',
      conet_node: 0, vme_base_address: 0, comment: '',
    };
  }

  async function createDigitizer() {
    creatingDigitizer = true;
    try {
      await api.post('/hardware/caen-digitizers', newDigitizer);
      showNewDigitizerModal = false;
      await fetchDigitizers();
      resetDigitizerForm();
    } catch (err: any) {
      toast.error(err.response?.data?.detail || 'Failed to create digitizer');
    } finally {
      creatingDigitizer = false;
    }
  }

  function openEditDigitizerModal(d: Digitizer) {
    editDigitizer = { ...d };
    showEditDigitizerModal = true;
  }

  async function updateDigitizer() {
    updatingDigitizer = true;
    try {
      await api.put(`/hardware/caen-digitizers/${editDigitizer.id}`, editDigitizer);
      showEditDigitizerModal = false;
      await fetchDigitizers();
    } catch (err: any) {
      toast.error(err.response?.data?.detail || 'Failed to update digitizer');
    } finally {
      updatingDigitizer = false;
    }
  }

  async function deleteDigitizer(d: Digitizer) {
    if (!confirm(`Delete digitizer "${d.name}"?`)) return;
    try {
      await api.delete(`/hardware/caen-digitizers/${d.id}`);
      toast.success(`Digitizer "${d.name}" deleted`);
      await fetchDigitizers();
    } catch (err: any) {
      toast.error(formatApiError(err, 'Failed to delete digitizer'));
    }
  }

  async function testDigitizer(d: Digitizer) {
    testingDigitizerId = d.id;
    try {
      const { data } = await api.post(`/hardware/caen-digitizers/${d.id}/test`);
      if (data.success) {
        toast.success(`Connected: ${data.model_name} (SN ${data.serial_number}), link ${data.link_used}`);
      } else {
        toast.error((data.error || 'Connection failed') + (data.hint ? ' — ' + data.hint : ''));
      }
    } catch (err: any) {
      toast.error(err.response?.data?.detail || 'Connection test failed');
    } finally {
      testingDigitizerId = null;
    }
  }

  async function resetDigitizer(d: Digitizer) {
    if (!confirm(`Reset digitizer "${d.name}" to factory defaults? This will stop any active acquisition and discard the current configuration.`)) return;
    resettingDigitizerId = d.id;
    try {
      const { data } = await api.post(`/hardware/caen-digitizers/${d.id}/reset`);
      if (data.success) {
        toast.success(`Digitizer "${d.name}" reset to defaults`);
      } else {
        toast.error((data.error || 'Reset failed') + (data.hint ? ' — ' + data.hint : ''));
      }
    } catch (err: any) {
      toast.error(err.response?.data?.detail || 'Reset failed');
    } finally {
      resettingDigitizerId = null;
    }
  }

  async function scanDigitizers() {
    showScanDigitizerModal = true;
    scanningDigitizers = true;
    scannedDevices = [];
    try {
      const { data } = await api.post('/hardware/caen-digitizers/scan', {
        connection_type: newDigitizer.connection_type,
        conet_node: newDigitizer.conet_node,
        vme_base_address: newDigitizer.vme_base_address,
      });
      scannedDevices = data.devices ?? [];
    } catch (err: any) {
      toast.error(err.response?.data?.detail || 'Digitizer scan failed');
    } finally {
      scanningDigitizers = false;
    }
  }

  function useScannedLink(device: { link: string }) {
    newDigitizer.arg = device.link;
    showScanDigitizerModal = false;
    showNewDigitizerModal = true;
  }

  // ── VME bridges ───────────────────────────────────────────────

  interface VMEBridge {
    id: number;
    name: string;
    link: number;
    comment: string;
  }

  let bridges: VMEBridge[] = $state([]);
  let showNewBridgeModal = $state(false);
  let showEditBridgeModal = $state(false);
  let creatingBridge = $state(false);
  let updatingBridge = $state(false);
  let testingBridgeId: number | null = $state(null);
  let resettingBridgeId: number | null = $state(null);
  let showScanBridgeModal = $state(false);
  let scanningBridges = $state(false);
  let scannedBridges: { link: number; fw_release: string; driver_release: string; rotary_switches: number }[] = $state([]);

  let newBridge = $state({ name: '', link: 0, comment: '' });
  let editBridge = $state({ id: 0, name: '', link: 0, comment: '' });

  async function fetchBridges() {
    try {
      const { data } = await api.get('/hardware/caen-vme-bridges');
      bridges = data;
    } catch {}
  }

  function resetBridgeForm() {
    newBridge = { name: '', link: 0, comment: '' };
  }

  async function createBridge() {
    creatingBridge = true;
    try {
      await api.post('/hardware/caen-vme-bridges', newBridge);
      showNewBridgeModal = false;
      await fetchBridges();
      resetBridgeForm();
    } catch (err: any) {
      toast.error(err.response?.data?.detail || 'Failed to create VME bridge');
    } finally {
      creatingBridge = false;
    }
  }

  function openEditBridgeModal(b: VMEBridge) {
    editBridge = { ...b };
    showEditBridgeModal = true;
  }

  async function updateBridge() {
    updatingBridge = true;
    try {
      await api.put(`/hardware/caen-vme-bridges/${editBridge.id}`, editBridge);
      showEditBridgeModal = false;
      await fetchBridges();
    } catch (err: any) {
      toast.error(err.response?.data?.detail || 'Failed to update VME bridge');
    } finally {
      updatingBridge = false;
    }
  }

  async function deleteBridge(b: VMEBridge) {
    if (!confirm(`Delete VME bridge "${b.name}"?`)) return;
    try {
      await api.delete(`/hardware/caen-vme-bridges/${b.id}`);
      toast.success(`VME bridge "${b.name}" deleted`);
      await fetchBridges();
    } catch (err: any) {
      toast.error(formatApiError(err, 'Failed to delete VME bridge'));
    }
  }

  async function testBridge(b: VMEBridge) {
    testingBridgeId = b.id;
    try {
      const { data } = await api.post(`/hardware/caen-vme-bridges/${b.id}/test`);
      if (data.success) {
        toast.success(`Connected: link ${data.link}, FW ${data.fw_release}, driver ${data.driver_release}, rotary switches 0x${data.rotary_switches.toString(16).padStart(4, '0')}`);
      } else {
        toast.error(data.error || 'Connection test failed');
      }
    } catch (err: any) {
      toast.error(err.response?.data?.detail || 'Connection test failed');
    } finally {
      testingBridgeId = null;
    }
  }

  async function systemResetBridge(b: VMEBridge) {
    if (!confirm(`Assert SYSRES (system reset) on the VME crate via bridge "${b.name}" (link ${b.link})? This will reset all boards in the crate.`)) return;
    resettingBridgeId = b.id;
    try {
      const { data } = await api.post(`/hardware/caen-vme-bridges/${b.id}/system_reset`);
      if (data.success) {
        toast.success(`SYSRES asserted on bridge "${b.name}"`);
      } else {
        toast.error(data.error || 'System reset failed');
      }
    } catch (err: any) {
      toast.error(err.response?.data?.detail || 'System reset failed');
    } finally {
      resettingBridgeId = null;
    }
  }

  async function scanBridges() {
    showScanBridgeModal = true;
    scanningBridges = true;
    scannedBridges = [];
    try {
      const { data } = await api.post('/hardware/caen-vme-bridges/scan');
      scannedBridges = data.devices ?? [];
    } catch (err: any) {
      toast.error(err.response?.data?.detail || 'VME bridge scan failed');
    } finally {
      scanningBridges = false;
    }
  }

  function useScannedBridge(bridge: { link: number }) {
    newBridge.link = bridge.link;
    showScanBridgeModal = false;
    showNewBridgeModal = true;
  }
</script>

<div class="flex items-center justify-between my-2 mb-4">
  <div class='flex items-center justify-between'>
    <h1 class="uppercase text-4xl p-2 bg-neutral">  
      <strong>hardware</strong>
    </h1>
  </div>
</div>

<div class="card bg-base-200">
  <div class="card-body">
    <div class="flex items-center justify-between">
      <h2 class="card-title text-xl">CAEN Power Supplies</h2>
      <button class="btn btn-primary btn-sm" onclick={() => { showNewModal = true; }}>
        <Plus class="size-4" /> New Power Supply
      </button>
    </div>

    <div class="overflow-x-auto">
      <table class="table">
        <thead>
          <tr>
            <th>ID</th>
            <th>Name</th>
            <th>System Type</th>
            <th>Link Type</th>
            <th>Argument</th>
            <th>Username</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          {#each supplies as ps}
            <tr>
              <td>{ps.id}</td>
              <td>{ps.name}</td>
                  <td>{typeLabel(ps.system_type, systemTypes)}</td>
                  <td>{typeLabel(ps.link_type, linkTypes)}</td>
              <td class="max-w-40 truncate">{ps.arg}</td>
              <td>{ps.username}</td>
              <td class="flex gap-1">
                <button class="btn btn-ghost btn-sm" onclick={() => openEditModal(ps)}>
                  <Pencil class="size-4" />
                </button>
                <button class="btn btn-ghost btn-sm text-error" onclick={() => deletePS(ps)}>
                  <Trash2 class="size-4" />
                </button>
              </td>
            </tr>
          {:else}
            <tr>
              <td colspan="7" class="text-center py-8 text-base-content/50">No power supplies configured.</td>
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
  </div>
</div>

<div class="card bg-base-200 mt-6">
  <div class="card-body">
    <div class="flex items-center justify-between">
      <h2 class="card-title text-xl">CAEN Digitizers</h2>
      <div class="flex gap-2">
        <button class="btn btn-outline btn-sm" onclick={scanDigitizers} disabled={scanningDigitizers}>
          {scanningDigitizers ? 'Scanning...' : 'Scan Connected Digitizers'}
        </button>
        <button class="btn btn-primary btn-sm" onclick={() => { showNewDigitizerModal = true; }}>
          <Plus class="size-4" /> New Digitizer
        </button>
      </div>
    </div>

    <div class="overflow-x-auto">
      <table class="table">
        <thead>
          <tr>
            <th>ID</th>
            <th>Name</th>
            <th>Board Model</th>
            <th>Link</th>
            <th>Connection Type</th>
            <th>Argument</th>
            <th>Conet Node</th>
            <th>VME Base</th>
            <th>Comment</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          {#each digitizers as d}
            <tr>
              <td>{d.id}</td>
              <td>{d.name}</td>
              <td>{typeLabel(d.board_model, boardModels)}</td>
              <td>{d.link}</td>
              <td>{typeLabel(d.connection_type, digitizerConnTypes)}</td>
              <td class="max-w-40 truncate">{d.arg}</td>
              <td>{d.conet_node}</td>
              <td>{d.vme_base_address}</td>
              <td class="max-w-40 truncate">{d.comment}</td>
              <td class="flex gap-1 items-center">
                <button class="btn btn-ghost btn-sm" onclick={() => testDigitizer(d)} disabled={testingDigitizerId === d.id}>
                  {testingDigitizerId === d.id ? 'Testing...' : 'Test'}
                </button>
                <button class="btn btn-ghost btn-sm" title="Reset to defaults" aria-label="Reset to defaults" onclick={() => resetDigitizer(d)} disabled={resettingDigitizerId === d.id}>
                  {#if resettingDigitizerId === d.id}
                    <span class="loading loading-spinner loading-xs"></span>
                  {:else}
                    <Zap class="size-4" />
                  {/if}
                </button>
                <button class="btn btn-ghost btn-sm" onclick={() => openEditDigitizerModal(d)}>
                  <Pencil class="size-4" />
                </button>
                <button class="btn btn-ghost btn-sm text-error" onclick={() => deleteDigitizer(d)}>
                  <Trash2 class="size-4" />
                </button>
              </td>
            </tr>
          {:else}
            <tr>
              <td colspan="9" class="text-center py-8 text-base-content/50">No digitizers configured.</td>
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
  </div>
</div>

<div class="card bg-base-200 mt-6">
  <div class="card-body">
    <div class="flex items-center justify-between">
      <h2 class="card-title text-xl">CAEN VME Bridges</h2>
      <div class="flex gap-2">
        <button class="btn btn-outline btn-sm" onclick={scanBridges} disabled={scanningBridges}>
          {scanningBridges ? 'Scanning...' : 'Scan Connected Bridges'}
        </button>
        <button class="btn btn-primary btn-sm" onclick={() => { showNewBridgeModal = true; }}>
          <Plus class="size-4" /> New Bridge
        </button>
      </div>
    </div>

    <div class="overflow-x-auto">
      <table class="table">
        <thead>
          <tr>
            <th>ID</th>
            <th>Name</th>
            <th>Link</th>
            <th>Comment</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          {#each bridges as b}
            <tr>
              <td>{b.id}</td>
              <td>{b.name}</td>
              <td>{b.link}</td>
              <td class="max-w-40 truncate">{b.comment}</td>
              <td class="flex gap-1 items-center">
                <button class="btn btn-ghost btn-sm" onclick={() => testBridge(b)} disabled={testingBridgeId === b.id}>
                  {testingBridgeId === b.id ? 'Testing...' : 'Test'}
                </button>
                <button class="btn btn-ghost btn-sm" title="Assert SYSRES on crate" aria-label="System reset" onclick={() => systemResetBridge(b)} disabled={resettingBridgeId === b.id}>
                  {#if resettingBridgeId === b.id}
                    <span class="loading loading-spinner loading-xs"></span>
                  {:else}
                    <Zap class="size-4" />
                  {/if}
                </button>
                <button class="btn btn-ghost btn-sm" onclick={() => openEditBridgeModal(b)}>
                  <Pencil class="size-4" />
                </button>
                <button class="btn btn-ghost btn-sm text-error" onclick={() => deleteBridge(b)}>
                  <Trash2 class="size-4" />
                </button>
              </td>
            </tr>
          {:else}
            <tr>
              <td colspan="5" class="text-center py-8 text-base-content/50">No VME bridges configured.</td>
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
  </div>
</div>

{#if showNewModal}
  <div class="modal modal-open">
    <div class="modal-box max-w-xl max-h-[85vh] overflow-y-auto">
      <h3 class="text-2xl font-bold mb-4">New Power Supply</h3>
      <div class="flex flex-col gap-4">
        <label class="form-control flex flex-col">
          <span class="label-text">Name</span>
          <input type="text" class="input input-bordered" bind:value={newPS.name} placeholder="e.g. CAEN Main Rack" />
        </label>

          <div class="grid grid-cols-2 gap-4">
            <label class="form-control flex flex-col">
              <span class="label-text">System Type</span>
              <select class="select select-bordered" bind:value={newPS.system_type}>
                {#each systemTypes as st}
                  <option value={st.value}>{st.label} ({st.value})</option>
                {/each}
              </select>
            </label>
            <label class="form-control flex flex-col">
              <span class="label-text">Link Type</span>
              <select class="select select-bordered" bind:value={newPS.link_type}>
                {#each linkTypes as lt}
                  <option value={lt.value}>{lt.label} ({lt.value})</option>
                {/each}
              </select>
            </label>
          </div>

        <label class="form-control flex flex-col">
          <span class="label-text">Argument (connection string / IP)</span>
          <input type="text" class="input input-bordered" bind:value={newPS.arg} placeholder="e.g. 192.168.1.100" />
        </label>

        <div class="grid grid-cols-2 gap-4">
          <label class="form-control flex flex-col">
            <span class="label-text">Username</span>
            <input type="text" class="input input-bordered" bind:value={newPS.username} />
          </label>
          <label class="form-control flex flex-col">
            <span class="label-text">Password</span>
            <input type="password" class="input input-bordered" bind:value={newPS.password} />
          </label>
        </div>
      </div>

      <div class="modal-action">
        <button class="btn" onclick={() => { showNewModal = false; resetForm(); }}>Cancel</button>
        <button class="btn btn-primary" onclick={createPS} disabled={creating}>
          {creating ? 'Creating...' : 'Create'}
        </button>
      </div>
    </div>
    <div class="modal-backdrop" onclick={() => { showNewModal = false; resetForm(); }} onkeydown={() => { showNewModal = false; resetForm(); }}></div>
  </div>
{/if}

{#if showEditModal}
  <div class="modal modal-open">
    <div class="modal-box max-w-xl max-h-[85vh] overflow-y-auto">
      <h3 class="text-2xl font-bold mb-4">Edit Power Supply</h3>

      <div class="flex flex-col gap-4">
        <label class="form-control flex flex-col">
          <span class="label-text">Name</span>
          <input type="text" class="input input-bordered" bind:value={editPS.name} />
        </label>

        <div class="grid grid-cols-2 gap-4">
          <label class="form-control flex flex-col">
            <span class="label-text">System Type</span>
            <select class="select select-bordered" bind:value={editPS.system_type}>
              {#each systemTypes as st}
                <option value={st.value}>{st.label} ({st.value})</option>
              {/each}
            </select>
          </label>
          <label class="form-control flex flex-col">
            <span class="label-text">Link Type</span>
            <select class="select select-bordered" bind:value={editPS.link_type}>
              {#each linkTypes as lt}
                <option value={lt.value}>{lt.label} ({lt.value})</option>
              {/each}
            </select>
          </label>
        </div>

        <label class="form-control flex flex-col">
          <span class="label-text">Argument (connection string / IP)</span>
          <input type="text" class="input input-bordered" bind:value={editPS.arg} />
        </label>

        <div class="grid grid-cols-2 gap-4">
          <label class="form-control flex flex-col">
            <span class="label-text">Username</span>
            <input type="text" class="input input-bordered" bind:value={editPS.username} />
          </label>
          <label class="form-control flex flex-col">
            <span class="label-text">Password</span>
            <input type="password" class="input input-bordered" bind:value={editPS.password} placeholder="Leave blank to keep current" />
          </label>
        </div>
      </div>

      <div class="modal-action">
        <button class="btn" onclick={() => { showEditModal = false; }}>Cancel</button>
        <button class="btn btn-primary" onclick={updatePS} disabled={updating}>
          {updating ? 'Saving...' : 'Save'}
        </button>
      </div>
    </div>
    <div class="modal-backdrop" onclick={() => { showEditModal = false; }} onkeydown={() => { showEditModal = false; }}></div>
  </div>
{/if}

{#if showNewDigitizerModal}
  <div class="modal modal-open">
    <div class="modal-box max-w-2xl max-h-[85vh] overflow-y-auto">
      <h3 class="text-2xl font-bold mb-4">New Digitizer</h3>

      <div class="flex flex-col gap-4">
        <label class="form-control flex flex-col">
          <span class="label-text">Name</span>
          <input type="text" class="input input-bordered" bind:value={newDigitizer.name} placeholder="e.g. DT5743 Detector Digitizer" />
        </label>

        <div class="grid grid-cols-2 gap-4">
          <label class="form-control flex flex-col">
            <span class="label-text">Board Model</span>
            <select class="select select-bordered" bind:value={newDigitizer.board_model}>
              {#each boardModels as bm}
                <option value={bm.value}>{bm.label} ({bm.value})</option>
              {/each}
            </select>
          </label>
          <label class="form-control flex flex-col">
            <span class="label-text">Link</span>
            <input type="number" class="input input-bordered" bind:value={newDigitizer.link} />
          </label>
          <label class="form-control flex flex-col">
            <span class="label-text">Connection Type</span>
            <select class="select select-bordered" bind:value={newDigitizer.connection_type}>
              {#each digitizerConnTypes as ct}
                <option value={ct.value}>{ct.label} ({ct.value})</option>
              {/each}
            </select>
          </label>
        </div>

        <label class="form-control flex flex-col">
          <span class="label-text">Argument (link number or IP)</span>
          <input type="text" class="input input-bordered" bind:value={newDigitizer.arg} placeholder="e.g. 0 for USB, or 192.168.1.100 for ETH_V4718" />
        </label>

        <div class="grid grid-cols-2 gap-4">
          <label class="form-control flex flex-col">
            <span class="label-text">Conet Node</span>
            <input type="number" class="input input-bordered" bind:value={newDigitizer.conet_node} />
          </label>
          <label class="form-control flex flex-col">
            <span class="label-text">VME Base Address</span>
            <input type="number" class="input input-bordered" bind:value={newDigitizer.vme_base_address} />
          </label>
        </div>

        <label class="form-control flex flex-col">
          <span class="label-text">Comment</span>
          <textarea class="textarea textarea-bordered" bind:value={newDigitizer.comment} placeholder="Optional notes"></textarea>
        </label>
      </div>

      <div class="modal-action">
        <button class="btn" onclick={() => { showNewDigitizerModal = false; resetDigitizerForm(); }}>Cancel</button>
        <button class="btn btn-primary" onclick={createDigitizer} disabled={creatingDigitizer}>
          {creatingDigitizer ? 'Creating...' : 'Create'}
        </button>
      </div>
    </div>
    <div class="modal-backdrop" onclick={() => { showNewDigitizerModal = false; resetDigitizerForm(); }} onkeydown={() => { showNewDigitizerModal = false; resetDigitizerForm(); }}></div>
  </div>
{/if}

{#if showEditDigitizerModal}
  <div class="modal modal-open">
    <div class="modal-box max-w-2xl max-h-[85vh] overflow-y-auto">
      <h3 class="text-2xl font-bold mb-4">Edit Digitizer</h3>

      <div class="flex flex-col gap-4">
        <label class="form-control flex flex-col">
          <span class="label-text">Name</span>
          <input type="text" class="input input-bordered" bind:value={editDigitizer.name} />
        </label>

        <div class="grid grid-cols-2 gap-4">
          <label class="form-control flex flex-col">
            <span class="label-text">Board Model</span>
            <select class="select select-bordered" bind:value={editDigitizer.board_model}>
              {#each boardModels as bm}
                <option value={bm.value}>{bm.label} ({bm.value})</option>
              {/each}
            </select>
          </label>
          <label class="form-control flex flex-col">
            <span class="label-text">Link</span>
            <input type="number" class="input input-bordered" bind:value={editDigitizer.link} />
          </label>
          <label class="form-control flex flex-col">
            <span class="label-text">Connection Type</span>
            <select class="select select-bordered" bind:value={editDigitizer.connection_type}>
              {#each digitizerConnTypes as ct}
                <option value={ct.value}>{ct.label} ({ct.value})</option>
              {/each}
            </select>
          </label>
        </div>

        <label class="form-control flex flex-col">
          <span class="label-text">Argument (link number or IP)</span>
          <input type="text" class="input input-bordered" bind:value={editDigitizer.arg} />
        </label>

        <div class="grid grid-cols-2 gap-4">
          <label class="form-control flex flex-col">
            <span class="label-text">Conet Node</span>
            <input type="number" class="input input-bordered" bind:value={editDigitizer.conet_node} />
          </label>
          <label class="form-control flex flex-col">
            <span class="label-text">VME Base Address</span>
            <input type="number" class="input input-bordered" bind:value={editDigitizer.vme_base_address} />
          </label>
        </div>

        <label class="form-control flex flex-col">
          <span class="label-text">Comment</span>
          <textarea class="textarea textarea-bordered" bind:value={editDigitizer.comment}></textarea>
        </label>
      </div>

      <div class="modal-action">
        <button class="btn" onclick={() => { showEditDigitizerModal = false; }}>Cancel</button>
        <button class="btn btn-primary" onclick={updateDigitizer} disabled={updatingDigitizer}>
          {updatingDigitizer ? 'Saving...' : 'Save'}
        </button>
      </div>
    </div>
    <div class="modal-backdrop" onclick={() => { showEditDigitizerModal = false; }} onkeydown={() => { showEditDigitizerModal = false; }}></div>
  </div>
{/if}

{#if showScanDigitizerModal}
  <div class="modal modal-open">
    <div class="modal-box max-w-xl">
      <h3 class="text-2xl font-bold mb-4">Connected Digitizers</h3>

      {#if scannedDevices.length > 0}
        <div class="overflow-x-auto">
          <table class="table">
            <thead>
              <tr>
                <th>Link</th>
                <th>Model</th>
                <th>Serial Number</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {#each scannedDevices as device}
                <tr>
                  <td>{device.link}</td>
                  <td>{device.model_name}</td>
                  <td>{device.serial_number}</td>
                  <td>
                    <button class="btn btn-primary btn-sm" onclick={() => useScannedLink(device)}>
                      Use this link
                    </button>
                  </td>
                </tr>
              {/each}
            </tbody>
          </table>
        </div>
        <p class="text-sm mt-2 text-base-content/60">Pick a device to prefill its link in the new digitizer form.</p>
      {:else if scanningDigitizers}
        <div class="flex flex-col items-center gap-3 py-6">
          <span class="loading loading-spinner loading-lg"></span>
          <p class="text-base-content/60">Scanning connected digitizers...</p>
        </div>
      {:else}
        <p class="text-base-content/60">No digitizers found. Check power, cabling, and the connection type, then try again.</p>
      {/if}

      <div class="modal-action">
        <button class="btn" onclick={() => { showScanDigitizerModal = false; }}>Close</button>
      </div>
    </div>
    <div class="modal-backdrop" onclick={() => { showScanDigitizerModal = false; }} onkeydown={() => { showScanDigitizerModal = false; }}></div>
  </div>
{/if}

{#if showNewBridgeModal}
  <div class="modal modal-open">
    <div class="modal-box max-w-xl">
      <h3 class="text-2xl font-bold mb-4">New VME Bridge</h3>

      <div class="flex flex-col gap-4">
        <label class="form-control flex flex-col">
          <span class="label-text">Name</span>
          <input type="text" class="input input-bordered" bind:value={newBridge.name} placeholder="e.g. V1718 Main Crate" />
        </label>

        <label class="form-control flex flex-col">
          <span class="label-text">USB Link</span>
          <input type="number" min="0" class="input input-bordered" bind:value={newBridge.link} />
        </label>

        <label class="form-control flex flex-col">
          <span class="label-text">Comment</span>
          <textarea class="textarea textarea-bordered" bind:value={newBridge.comment} placeholder="Optional notes"></textarea>
        </label>
      </div>

      <div class="modal-action">
        <button class="btn" onclick={() => { showNewBridgeModal = false; resetBridgeForm(); }}>Cancel</button>
        <button class="btn btn-primary" onclick={createBridge} disabled={creatingBridge}>
          {creatingBridge ? 'Creating...' : 'Create'}
        </button>
      </div>
    </div>
    <div class="modal-backdrop" onclick={() => { showNewBridgeModal = false; resetBridgeForm(); }} onkeydown={() => { showNewBridgeModal = false; resetBridgeForm(); }}></div>
  </div>
{/if}

{#if showEditBridgeModal}
  <div class="modal modal-open">
    <div class="modal-box max-w-xl">
      <h3 class="text-2xl font-bold mb-4">Edit VME Bridge</h3>

      <div class="flex flex-col gap-4">
        <label class="form-control flex flex-col">
          <span class="label-text">Name</span>
          <input type="text" class="input input-bordered" bind:value={editBridge.name} />
        </label>

        <label class="form-control flex flex-col">
          <span class="label-text">USB Link</span>
          <input type="number" min="0" class="input input-bordered" bind:value={editBridge.link} />
        </label>

        <label class="form-control flex flex-col">
          <span class="label-text">Comment</span>
          <textarea class="textarea textarea-bordered" bind:value={editBridge.comment}></textarea>
        </label>
      </div>

      <div class="modal-action">
        <button class="btn" onclick={() => { showEditBridgeModal = false; }}>Cancel</button>
        <button class="btn btn-primary" onclick={updateBridge} disabled={updatingBridge}>
          {updatingBridge ? 'Saving...' : 'Save'}
        </button>
      </div>
    </div>
    <div class="modal-backdrop" onclick={() => { showEditBridgeModal = false; }} onkeydown={() => { showEditBridgeModal = false; }}></div>
  </div>
{/if}

{#if showScanBridgeModal}
  <div class="modal modal-open">
    <div class="modal-box max-w-xl">
      <h3 class="text-2xl font-bold mb-4">Connected VME Bridges</h3>

      {#if scannedBridges.length > 0}
        <div class="overflow-x-auto">
          <table class="table">
            <thead>
              <tr>
                <th>Link</th>
                <th>Firmware</th>
                <th>Driver</th>
                <th>Rotary Switches</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {#each scannedBridges as bridge}
                <tr>
                  <td>{bridge.link}</td>
                  <td>{bridge.fw_release}</td>
                  <td>{bridge.driver_release}</td>
                  <td>0x{bridge.rotary_switches.toString(16).padStart(4, '0')}</td>
                  <td>
                    <button class="btn btn-primary btn-sm" onclick={() => useScannedBridge(bridge)}>
                      Use this link
                    </button>
                  </td>
                </tr>
              {/each}
            </tbody>
          </table>
        </div>
        <p class="text-sm mt-2 text-base-content/60">Pick a bridge to prefill its link in the new bridge form.</p>
      {:else if scanningBridges}
        <div class="flex flex-col items-center gap-3 py-6">
          <span class="loading loading-spinner loading-lg"></span>
          <p class="text-base-content/60">Scanning connected bridges...</p>
        </div>
      {:else}
        <p class="text-base-content/60">No bridges found. Check power and the USB cable, then try again.</p>
      {/if}

      <div class="modal-action">
        <button class="btn" onclick={() => { showScanBridgeModal = false; }}>Close</button>
      </div>
    </div>
    <div class="modal-backdrop" onclick={() => { showScanBridgeModal = false; }} onkeydown={() => { showScanBridgeModal = false; }}></div>
  </div>
{/if}

