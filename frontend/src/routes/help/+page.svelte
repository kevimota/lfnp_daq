<script lang="ts">
  import { marked } from 'marked';
  import guide from '$lib/content/user-guide.md?raw';

  const html = marked.parse(guide, { async: false });
</script>

<svelte:head>
  <title>Help — LFNP DAQ</title>
</svelte:head>

<h1 class="w-fit uppercase text-4xl my-2 mb-4 p-2 bg-neutral">
  <strong>Help</strong>
</h1>

<article class="prose prose-invert max-w-none">
  {@html html}
</article>
