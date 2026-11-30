<script lang="ts">
  import { Marked, type Tokens } from 'marked';

  let { markdown }: { markdown: string } = $props();

  // Guide pages link to each other as `page.md` so the same files work in the
  // app and on GitHub Pages. Map those links to the app's help routes here.
  const marked = new Marked({
    renderer: {
      link({ href, title, tokens }: Tokens.Link) {
        const match = href.match(/^(?:\.\/)?([a-z0-9-]+)\.md(#.*)?$/i);
        if (!match) return false;

        const [, slug, hash = ''] = match;
        const target = slug === 'index' ? `/help${hash}` : `/help/${slug}${hash}`;
        const titleAttr = title ? ` title="${title}"` : '';
        return `<a href="${target}"${titleAttr}>${this.parser.parseInline(tokens)}</a>`;
      }
    }
  });

  const html = $derived(marked.parse(markdown, { async: false }));
</script>

<article class="prose prose-invert max-w-none">
  {@html html}
</article>
