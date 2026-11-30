<script lang="ts">
  import HelpArticle from '$lib/components/HelpArticle.svelte';
  import { guidePages } from '$lib/content/guide';

  const index = guidePages.find((p) => p.slug === '')!;
</script>

<HelpArticle markdown={index.markdown} />
